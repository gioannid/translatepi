import threading
import asyncio
import sys
from datetime import datetime
from typing import Union
import logging
import time
import importlib
# project dependencies
sys.path.append('../../src')
from server.api import *
import server.globals as serv
import translators
import translation_content
import subtitles_utils
import server.telegram_bot
sys.path.append('../../server')
import translate_pi_server_config # type: ignore

TRANSLATORS_MODULE = importlib.import_module("translators")
DEFAULT_TRANSLATOR = "Gpt4FreeTranslator"

class Workers:

    _instances = {}
    _instancesLock = threading.Lock()
    _event_loop = None
    
    class _FrozenWorkers:
        
        @classmethod
        def __enter__(cls):
            Workers._instancesLock.acquire()
            return {k:v for k,v in Workers._instances.items() if v}
    
        @classmethod
        def __exit__(cls, exc_type, exc_value, exc_tb):
            Workers._instancesLock.release()

    
    def __new__(cls, ident:str|None=None, **_):
        with cls._instancesLock:
            if ident is None:
                return {k:v for k,v in cls._instances.items() if v}
            if (ident in cls._instances) and cls._instances[ident]:
                return cls._instances[ident]
            else:
                instance = super(Workers, cls).__new__(cls)
                cls._instances[ident] = instance
                serv.LOGGER.info(f"Worker {ident} created")
                return instance
            
    @classmethod
    def _setup_event_loop(cls):
        assert not cls._event_loop, "_setup_event_loop() called multiple times"
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        cls._event_loop = loop
        loop.run_forever()
            
    @classmethod
    def get_event_loop(cls):
        with cls._instancesLock:
            if not cls._event_loop:
                serv.LOGGER.info("Initializing worker thread...")
                threading.Thread(target=cls._setup_event_loop, daemon=True).start()
                while not cls._event_loop:
                    time.sleep(1)
                serv.LOGGER.info("...done!")
            return cls._event_loop
        
    @classmethod
    def frozen(cls):
        return cls._FrozenWorkers()

    @classmethod
    def getIfExists(cls, ident:str) -> Union["Workers",None]:
        with cls._instancesLock:
            return cls._instances[ident] if ident in cls._instances else None
        
    @classmethod
    def processIf(cls, predicate, action) -> list:
        with cls._instancesLock:
            return [action(x) for x in cls._instances.values() if x and predicate(x)]
        
    @classmethod
    def _parseBotReply(cls, reply:str, notification:str):
        cookies = translators.parseCookies(reply)
        if notification and len(cookies) > 0:
            start = notification.find("|")
            end = notification.find("|", start + 1)
            if start > 0 and end > start:
                name = notification[start+1:end]
                serv.LOGGER.info(f"Received {len(cookies)} cookies for {name} via Telegram")
                worker = cls.getIfExists(name)
                if worker:
                    worker._cookies = cookies
                    worker.run(False)
                else:
                    serv.LOGGER.error(f"Worker {name} not found!")
                    
    @classmethod
    def notifier(cls, restart:bool=True) -> server.telegram_bot.TelegramBot|None:
        if serv.DEBUG_SKIP_NOTIFICATIONS or serv.isDebug():
            return None
        with cls._instancesLock:
            if not hasattr(cls, "_telegram_bot"):
                try:
                    cls._telegram_bot = server.telegram_bot.TelegramBot(cls._parseBotReply)
                except Exception as e:
                    serv.LOGGER.warning(str(e))
                    cls._telegram_bot = None
            if cls._telegram_bot and not cls._telegram_bot.running and translate_pi_server_config.TELEGRAM_BOT_TOKEN and restart:
                cls._telegram_bot.run()
            return cls._telegram_bot

    
    def __init__(self, ident:str, 
                 *,
                 provider:str|None=None,
                 cookies:list[dict]|None=None,
                 proxies:list[str|None]|None=None,
                 password:str|None=None,
                 **translator_args):
        if not hasattr(self, "id"):
            self.id = ident
            if translation_content.DEBUG_SIMULATE_TRANSLATION:
                provider = "UppercaseTranslator"
            elif not provider:
                provider = DEFAULT_TRANSLATOR
            self.clazz = getattr(TRANSLATORS_MODULE, provider)
            self.lastError = None
            self._serviceInterrupt = threading.Event()
            self._testJob = None
            self._running = False
            self._runningJob = None
            self._abortRunning = False
            self._jobMoved = False
            self.onHold = False
            if cookies is None:
                self._cookies = []
            self.translator_args = {}
            self.proxies = serv.translator_config(provider, "proxies") or []
            self.TEST_JOB_ID = f"Bot Test for {self.id}"
        elif provider:
            assert provider == self.clazz.__name__, f"Cannot mutate a {self.clazz.__name__} Worker to {provider}"
        if cookies is not None:
            self._cookies = cookies
        if proxies is not None:
            self.proxies = proxies
        if translator_args:
            for k,v in translator_args.items():
                if v is not None:
                    self.translator_args[k] = v
            if password is not None:
                self.translator_args[FIELD_PASSWORD] = password


    def __eq__(self, other):
        if type(self) != type(other):
            return False
        return self.id == other.id

    @property
    def isRunning(self) -> bool:
        return self._running

    @property
    def isTerminating(self) -> bool:
        return self._serviceInterrupt.isSet()

    @property
    def runningJob(self) -> TranslateJob|None:
        return self._runningJob if (not self._abortRunning and not self._jobMoved) else None
    
    def abortRunningJob(self, job_moved:bool=False) -> TranslateJob|None:
        runningJob = self._runningJob if (job_moved or not self._abortRunning) else None
        serv.LOGGER.debug(f"{'Moving' if job_moved else 'Aborting'} running job {runningJob.id if runningJob else 'None'} from {self.id}")
        if runningJob:
            self._abortRunning = True
            self._jobMoved = job_moved
            if not job_moved and (translator := runningJob.translator(self.id, running_only=True)):
                translator.interrupt()
            if (content := runningJob.content) and (len(content.pending_entries()) > 0):
                runningJob.max_services = runningJob.services - 1
                serv.LOGGER.debug("New max_services: " + str(runningJob.max_services))
                if runningJob.max_services < 0: # type: ignore
                    serv.LOGGER.warning("Lost track of job assignment to services")
                    runningJob.max_services = 0
            return runningJob
        return None
    
    @property
    def cookies(self) -> list[dict]:
        return self._cookies
    
    def notify(self, text:str, level:int=logging.WARNING) -> bool:
        serv.LOGGER.log(level, f"{text} @ {self.id}")
        if bot := self.notifier():
            assert serv.LOG_HANDLER.formatter, "No serv.LOG_HANDLER.formatter found"
            notification = subtitles_utils.escape_markdown(serv.LOG_HANDLER.formatter.format(
                    logging.LogRecord(self.id, level, "", 0, "\n*" + text + "*", None, None)), skip="*")
            if level >= logging.WARNING:
                notification = notification.replace("WARNING", "*WARNING*")
                notification = notification.replace("ERROR", "*ERROR*")
            if r := bot.notify(notification):
                serv.LOGGER.debug("- above notification not sent: " + r)
            return not r
        else:
            return False
        
    def job_acceptable(self, job:TranslateJob) -> bool:
        return (job.translator_classes is None) or (self.clazz.__name__ in job.translator_classes)
        
    def availableExternalJob(self) -> tuple[TranslateJob|None,Union["Workers",None]]:
        with self._instancesLock:
           for worker in self._instances.values():
                if      (worker and 
                        (worker != self) and 
                        (job := worker.runningJob) and 
                        (not isinstance(job, TestJob)) and
                        self.job_acceptable(job) and
                        (translator := job.translator(worker.id, running_only=True)) and 
                        (translator.onHold or 
                            ((job.services < job.max_services) and (content := job.content) and (len(content.pending_entries()) > 0)))
                ):
                    serv.LOGGER.debug(f"Proposing undertaking job ({job.id}, held={translator.onHold}) @ {self.id} from {worker.id}...")
                    return job, worker if translator.onHold else None
        return self._testJob, None
    
    def _undertakeExternalJob(self, externalJob:TranslateJob, oldWorker:Union["Workers",None]) -> TranslateJob|None:
        if externalJob == self._testJob:
            self._testJob = None
        else:
            if oldWorker:
                if ((content := externalJob.content) is None) or (len(content.pending_entries()) == 0):
                    serv.LOGGER.info(f"Found finished held job {externalJob.id} from {oldWorker.id}, discarding")
                    externalJob.initTranslator(oldWorker.id, self.clazz, move_to=oldWorker.id)
                    externalJob = None # type: ignore
                else:
                    try:
                        externalJob.initTranslator(oldWorker.id, self.clazz, move_to=self.id)
                        serv.LOGGER.info(f"Undertaken job {externalJob.id} @ {self.id} from {oldWorker.id}")
                    except Exception as e:
                        serv.LOGGER.warning(f"Could not move {externalJob.id} @ {self.id} from {oldWorker.id}: {str(e)}")
                        return None
                oldJob = oldWorker.abortRunningJob(job_moved=True)
                if not externalJob and oldJob and oldJob.services == 0:
                   serv.LOGGER.debug(f"No more running instances for {oldJob.id}, storing in DONE")
                   oldJob.closeTranslator(oldWorker.id)
                   serv.jobsDone.put(oldJob)
            else:
                serv.LOGGER.info(f"Additional worker for job {externalJob.id} @ {self.id}")
        return externalJob

    async def _run(self):
        if self._serviceInterrupt.is_set():
            raise PermissionError(f"Cannot start worker {self.id} while it is requested to stop")
        if self._running:
            raise PermissionError(f"Cannot start worker {self.id} while it is already running")
        try:
            self._running = True
            #self._serviceInterrupt.clear()
            self.notify("Starting", level=logging.INFO)
            while True:
                if self._runningJob is None:
                    if serv.DEBUG_CONSOLE:
                        print("Waiting for job", end="", flush=True)
                    externalJob, externalJobWorker = self.availableExternalJob()
                    while (not externalJob) and (not serv.jobs.processIf(self.job_acceptable, lambda _: True)):
                        if serv.DEBUG_CONSOLE:
                            print(".", end="", flush=True)
                        await asyncio.sleep(1)
                        if self._serviceInterrupt.is_set():
                            break
                        externalJob, externalJobWorker = self.availableExternalJob()
                    if serv.DEBUG_CONSOLE:
                        print()
                    if self._serviceInterrupt.is_set():
                        break
                    if externalJob:
                        self._runningJob = self._undertakeExternalJob(externalJob, externalJobWorker)
                        time.sleep(0.2)
                    if not self._runningJob:
                        jobs = serv.jobs.removeIf(self.job_acceptable, first_n=1)
                        if not jobs:
                            continue
                        assert len(jobs) == 1, "Got more than one jobs to run: " + str(jobs)
                        self._runningJob = jobs[0]
                        
                self.notify(f"(Re-)starting job: {str(self._runningJob.id)}", level=logging.INFO)
                lastError = self.lastError
                self.lastError = None
                try:
                    if self._abortRunning:
                        raise InterruptedError("Interrupted while on hold")
                    assert self._event_loop
                    start_init = datetime.now()
                    serv.LOGGER.log(logging.VERBOSE, f"About to initialize translator @ {self.id}, existing workers: {str(self._runningJob._translators)}") # type: ignore
                    translator = await self._runningJob.initTranslatorAsync(self._event_loop, self.id, self.clazz)
                    serv.LOGGER.debug(f"Initializing translator for {self.id} took {(datetime.now() - start_init).total_seconds()} sec")
                    translator.configure(self.translator_args)
                    done = await translator.start(cookies=self.cookies, proxies=self.proxies, log_file=serv.SCRIPT_LOG_FILE_PATH + self.id + serv.SCRIPT_LOG_FILE_INFO)
                    if self._runningJob.id == self.TEST_JOB_ID and done < 2:
                        raise translators.ConnectionRejectedError(translators.RetryStrategy.ABORT(), failure="Verification failed")
                except translators.CookiesRejectedError as e:
                    if "anon" not in self.id.lower():
                        self.notify(str(e), level=logging.WARNING)
                    else:
                        serv.LOGGER.info(f"{str(e)} @ {self.id}")
                    self.lastError = e
                    self._serviceInterrupt.set()
                except translators.ConnectionRejectedError as e:
                    message = f'{str(e)}: Open provider in external browser and log in, then resubmit cookies' if isinstance(e, translators.CookiesRejectedError) else str(e)
                    self.notify(message, level=logging.WARNING)
                    self.lastError = e
                    self._serviceInterrupt.set()
                except translation_content.ExclusiveAccessViolationError as e:
                    self.notify(str(e), level=logging.WARNING)
                    self.lastError = e
                    self._serviceInterrupt.set()
                except InterruptedError as e:
                    serv.LOGGER.info(f"Interrupted job: {str(self._runningJob.id)} ({str(e)})")
                    self._abortRunning = False
                    if not self._jobMoved and (translator := self._runningJob.translator(self.id)):
                        translator.lastWarning = e
                except PermissionError as e:
                    serv.LOGGER.exception(f"{str(e)} @ {self.id}, will shortly retry...")
                    await asyncio.sleep(1)
                    continue
                
                if (translator := self._runningJob.translator(self.id)):
                    c = translator.completion
                    compl = f", completion {c[translation_content.Content.COMPLETION_TRANSLATED]}/{c[translation_content.Content.COMPLETION_TOTAL]}" if c else ""
                else:
                    compl = ""
                self.notify(f"Exited job: {str(self._runningJob.id)}{compl}", level=logging.INFO)
                if (translator and (not translator.onHold)) or not translator:
                    if not translator:
                        self._runningJob._loading_content = None
                    if not self._jobMoved:
                        try:
                            self._runningJob.closeTranslator(self.id)
                        except PermissionError as e:
                            serv.LOGGER.warning(f"{str(e)} @ {self.id}")
                        if self._runningJob.services == 0:
                            serv.jobsDone.put(self._runningJob)
                    self._jobMoved = False
                    self._runningJob = None
                if self._serviceInterrupt.is_set():
                    break
        except Exception as e:
            self.lastError = str(type(e).__name__) + ": " + str(e)
            self.notify(self.lastError, level=logging.ERROR)
            serv.LOGGER.exception(f"An unknown error occurred in {self.id}")
        finally:
            self.notify("Exiting", level=logging.INFO)
            self.onHold = False
            self._serviceInterrupt.clear()
            self._running = False
            with self._instancesLock:
                if self._instances[self.id] is None:
                    del self._instances[self.id]
                    serv.LOGGER.info(f"Worker {self.id} purged")

    def run(self, test:bool) -> bool:
        runningJob = self._runningJob
        if test and runningJob is None:
            self._testJob = JobClass.TEST.job({FIELD_ID: self.TEST_JOB_ID,
                                               FIELD_RETAIN_CONTENT: True, 
                                               FIELD_SOURCE_LANGUAGE: translate_pi_server_config.SOURCE_LANGUAGE,
                                               FIELD_TARGET_LANGUAGE: translate_pi_server_config.TARGET_LANGUAGE})
            serv.LOGGER.info(f"Preparing test job for {self.id}")
        else:
            self._testJob = None
        self._serviceInterrupt.clear()
        if not self._running:
            asyncio.run_coroutine_threadsafe(self._run(), self.get_event_loop())
            return True
        return False
            
    def stop(self, interrupt_job:bool=True):
        self._serviceInterrupt.set()
        if self._running:
            if (interrupt_job and 
               (runningJob := self._runningJob) and 
               (translator := runningJob.translator(self.id, running_only=True))):
                translator.interrupt()

    def summary(self) -> dict:
        runningJob = self._runningJob if not self._jobMoved else None
        if self.isRunning:
            if self.onHold:
                status = STATUS_ON_HOLD
            elif self.isTerminating:
                status = STATUS_TERMINATING
            elif type(runningJob) is TestJob:
                status = STATUS_VERIFYING 
            else:
                status = STATUS_RUNNING
        else:
            status = STATUS_NOT_STARTED
        summ = {FIELD_ID:self.id,
                FIELD_CLASS:self.clazz.__name__,
                FIELD_STATUS:status,
                FIELD_COOKIES_COUNT:len(self.cookies) if self.cookies else 0,
                FIELD_ERROR:str(self.lastError) if self.lastError else None,
                FIELD_RUNNING:runningJob.summary(self.id) if runningJob else None}
        if runningJob and (translator := runningJob.translator(self.id)):
            summ |= translator.configuration()
        else:
            summ |= self.clazz.default_configuration() | self.translator_args
        return summ
    
    def description(self) -> dict:
        description = self.summary()
        description[FIELD_COOKIES] = self.cookies
        description[FIELD_PROXIES] = self.proxies
        return description
                    
    def destroy(self):
        with self._instancesLock:
#            if self._instances[self.id] == self:
                self._instances[self.id] = None
        self.stop(interrupt_job=True)
