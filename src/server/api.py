import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, date, datetime
from abc import ABC, abstractmethod
from enum import Enum
import io
import urllib.parse
import threading
import requests
# project dependencies
sys.path.append('../../src')
import translators
import translation_content
# requirements
import pandas as pd
import srt

SERVICE_ANON = "anon"
FIELD_ID = "id"
FIELD_CLASS = "class"
FIELD_STATUS = "status"
FIELD_SCRIPT = "script"
FIELD_JSON = "json"
FIELD_WARNING = "last_warning"
FIELD_TIME_STARTED = "started"
FIELD_TIME_EXITED = "exited"
FIELD_LATEST_INDEX = "latest_index"
FIELD_LATEST_CONTENT = "latest_content"
FIELD_ERROR = "last_error"
FIELD_COOKIES = "cookies"
FIELD_COOKIES_COUNT = "cookies_count"
FIELD_COMPLETION = "completion"
FIELD_DEBUG = "debug"
FIELD_RUNNING = "running"
FIELD_PENDING = "pending"
FIELD_SERVICES = "services"
FIELD_TEST = "test"
FIELD_CONTENT = "content"
FIELD_RETAIN_CONTENT = "retain_content"
FIELD_PASSWORD = "(not used)"
FIELD_NOTIFIER = "notifications_active"
FIELD_MAX_SERVICES = "max_services"
FIELD_SCOPE = "scope"
FIELD_PROXIES = "proxies"
FIELD_SOURCE_LANGUAGE = "source_language"
FIELD_TARGET_LANGUAGE = "target_language"
STATUS_VERIFYING = "Verifying"
STATUS_LOADING = "Loading"
STATUS_RUNNING = "Running"
STATUS_TERMINATING = "Terminating"
STATUS_ON_HOLD = "On hold"
STATUS_EXITED = "Exited"
STATUS_NOT_STARTED = "Not started"
MIME_SCRIPT = "text/plain"
MIME_CONTENT = "application/json"
ALL_TRANSLATORS = [k for k in translators.DEFAULT_CONFIGURATION_OPTIONS.keys() if k != "StdIOTranslator"]

def populate_proxies(url:str) -> list[str|None]|None:
    """ Helper function to populate proxies from a given URL. 
        Format of the proxy data in the URL is:

        IP:port:username:password
    """
    response = requests.get(url)
    if response.status_code == 200:
        proxy_data = response.text
        proxy_entries = proxy_data.replace("\r", "").split("\n")
        formatted_proxies = []
        for entry in proxy_entries:
            if entry.strip():  # Skip empty lines
                ip, port, username, password = entry.split(":")
                formatted_proxy = f"http://{username}:{password}@{ip}:{port}"
                formatted_proxies.append(formatted_proxy)
        return formatted_proxies
    else:
        return None
    

class _UrlBuilder:
    
    def __init__(self, *args):
        self._schemas = args
        
    def path(self, **kwargs):
        for schema in self._schemas:
            kws = schema.split("/")
            for i in range(len(kws)):
                if kws[i] != "":
                    kw = kws[i][kws[i].find(":")+1:-1]
                    if kw in kwargs:
                        kws[i] = kwargs[kw]
                    else:
                        break
            else:
                if (len(kwargs) == len(kws)) or (kwargs=={} and kws==[""]):
                    return "/" + "/".join(kws)
                else:
                    return None
        return None

    def templates(self, subject):
        templates = []
        for schema in self._schemas:
            templates += [subject + "/" + schema]
        return templates

class Endpoint (Enum):
    """
    REST API endpoints factory, in the format: /endpoint/parameter1/parameter2
    
    URL construction: Endpoint().url(parameter_name1=parameter1, parameter_name2=parameter2) -> str
    """
    
    ROOT = _UrlBuilder("")
    """
    POST / {id, content, class, retain, services, max_services}
    submit new job

    GET / -> {
     'debug': bool,
     'id': str,
     'notifications_active': str,
     'pending': list[TranslateJob.summary],
     'services': list[Worker.summary]
    }
    all services and pending job details
    """
    
    DEBUG = _UrlBuilder("")
    """
    GET /debug 
    start streaming debug info (from all services combined)
    """
    
    SCRIPT = _UrlBuilder("<path:service>")
    """
    GET /script/<path:service>
    start streaming bot script produced by service (cumulative output)
    """

    CONTENT = _UrlBuilder("<string:jobclass>/<path:job>", "<path:service>")
    """
    GET content/<string:jobclass>
    start streaming translated content produced by service (cumulative output)

    GET /content/<string:jobclass>/<path:job> -> {
     'columns': list[str],
     'data': list[list[str]],
     'index': list[int]
    }
    translated content of job (job should have been submitted with retain=True)
    """

    RUNNING = _UrlBuilder("<string:jobclass>/<path:job>", "<path:service>", "")
    """
    GET /running/<string:jobclass>/<path:job> -> TranslateJob.description
    running job details

    DELETE /running/<string:jobclass>/<path:job>
    running job

    GET /running/<path:service> -> TranslateJob.description
    running job details relevant to service
    
    DELETE /running/<path:service>
    running job from service

    GET /running -> list[TranslateJob.description]
    running jobs details
    """
    
    SERVICES = _UrlBuilder("<path:service>", "")
    """
    POST /services {id, class, status, test, cookies, username, password, prompt}
    create new service or configure existing one
    
    GET /services -> list[Worker.summary = {
     'cookies_count': int,
     'id': str,
     'class': str,
     'last_error': Exception,
     'running': TranslateJob.summary,
     'status': STATUS,
     [translator-specific fields]
    }]
    all services summary
    
    DELETE /services/<path:service>
    existing service

    GET /services/<path:service> ->  Worker.description = {
     'cookies': list[dict],
     'cookies_count': int,
     'id': str,
     'class': str,
     'last_error': Exception,
     'running': TranslateJob.summary,
     'status': STATUS,
     [translator-specific fields]
    }
    existing service details
    """
    
    DONE = _UrlBuilder("<string:jobclass>")
    """
    GET /done/<string:jobclass> -> list[TranslateJob.description]
    done jobs details
    
    DELETE /done/<string:jobclass> 
    all done jobs
    """
    
    PENDING = _UrlBuilder("<string:jobclass>/<path:job>", "<string:jobclass>")
    """
    GET /pending/<string:jobclass> -> list[TranslateJob.summary = {
     'class': JobClass,
     ['services': list[str],]
     ['scope': str,]
     'running': list[str],
     ['conversation_max_messages': int,]
     ['conversation_messages': int,]
     'exited': str,
     'id': str,
     'last_warning': dict[Worker:Exception],
     'latest_content': dict[Worker:str],
     'latest_index': dict[Worker:int],
     'completion': dict['translated':int, 'skipped':int, 'total':int],
     'started': str,
     'max_services': int,
     'content': bool,
     'status': STATUS
    }]
    pending jobs details
    
    GET /pending/<string:jobclass>/<path:job> -> TranslateJob.description = {
     'class': JobClass,
     ['services': list[str],]
     ['scope': str,]
     'running': list[str],
     ['conversation_max_messages': int,]
     ['conversation_messages': int,]
     'exited': str,
     'id': str,
     'json': dict[Worker:dict],
     'last_warning': dict[Worker:Exception],
     'latest_content': dict[Worker:str],
     'latest_index': dict[Worker:int],
     'completion': dict['translated':int, 'skipped':int, 'total':int],
     'script': dict[Worker:str],
     'started': str,
     'max_services': int,
     'content': bool,
     'status': STATUS
    }
    pending job details
    
    DELETE /pending/<string:jobclass>/<path:job>
    pending job
    
    PUT /pending/<string:jobclass>/<path:job> {id, class}
    job in front of job named id
    """
   
    @staticmethod
    def quote(job) -> str:
        job = str(job)
        if job[0] == "/" or job[0] == "\\":
            job = "\\" + job
        return urllib.parse.quote(job)

    @staticmethod
    def unquote(job) -> str:
        #job = str(urllib.parse.unquote(job))
        if job[0] == "\\":
            job = job[1:]
        return job

    @classmethod
    def initLogger(cls, logger):
        cls.logger = logger

    @classmethod
    def init_from_host_port(cls, host:str, port:int):
        cls.SERVER = "http://" + host + ":" + str(port)

    @classmethod
    def init_from_url(cls, uri:str):
        cls.SERVER = uri

    def path(self) -> str:
        return "" if self == Endpoint.ROOT else ("/" + self.name.lower())
    
    def url(self, **kwargs) -> str:
        for key in kwargs.keys():
            kwargs[key] = self.quote(kwargs[key])
        path = self.value.path(**kwargs)
        if path is None:
            raise AssertionError(f"Not valid parameters for endpoint {self.name}: {str(kwargs)}")
        server = self.SERVER if hasattr(self, "SERVER") else ""
        return server + self.path() + path
    
    def template(self, *parameters) -> str:
        templates = self.value.templates(self.path())
        for template in templates:
            for parameter in parameters:
                if not parameter in template:
                    break
            else:
                p = 0 if parameters == ('',) else len(parameters)
                if p == template.count("<"):
                    if hasattr(self, "logger") and self.logger:
                        self.logger.info(f"Registering API template for endpoint {self.name}: {template}")
                    return template
        raise AssertionError(f"Endpoint {self.name} with parameters {parameters} not found")

    
class TranslateJob (ABC):
    """
    Base class for any translation job
    
    Derived classes should implement Translation factory method:
    _initializeContent(self) -> translation_content.Content
    """
    EXECUTOR = ThreadPoolExecutor()
    
    @classmethod
    def jobType(cls):
        if cls.__name__[-3:] == "Job":
            return cls.__name__[:-3].lower()
        else:
            return cls.__name__.lower()
        
    def __init__(self, **desc):
        self.id = desc[FIELD_ID]
        self.retain = desc.get(FIELD_RETAIN_CONTENT, False)
        self.debug = desc.get(FIELD_DEBUG, {})
        self.max_services:int = desc.get(FIELD_MAX_SERVICES, 1)
        self.translator_classes = desc.get(FIELD_SERVICES)
        assert self.translator_classes != [], "Cannot specify an empty list of services"
        if self.translator_classes is not None:
            for service in self.translator_classes:
                assert service in ALL_TRANSLATORS, "Unknown service: " + service
        self._translators = {}
        self._closed_translators = {}
        self._loading_content = None
        self._translatorsLock = threading.RLock()
        self._contentLock = threading.RLock()
        s = self.id.rfind("/")
        if s == -1:
            s = self.id.rfind("\\")
        self.debug["id"] = self.id[s+1:]
        self.source_language = f.capitalize() if (f := desc.get(FIELD_SOURCE_LANGUAGE)) is not None else None
        self.target_language = f.capitalize() if (f := desc.get(FIELD_TARGET_LANGUAGE)) is not None else None

    def __eq__(self, other):
        if type(self) != type(other):
            return False
        return ((self.id == other.id) and 
                ((not self.target_language) or (not other.target_language) or (self.target_language == other.target_language)) and
                ((not self.source_language) or (not other.source_language) or (self.source_language == other.source_language)))
    
    def __hash__(self):
        return hash(self.id) + 51 * hash(type(self)) + 53 * hash(self.source_language) + 57 * hash(self.target_language)
        
    @property
    def services(self) -> int:
        with self._translatorsLock:
            services = sum(1 for x in self._translators.values() if x)
            if self._loading_content: # FIXME
                services += 1
            if Endpoint.logger and Endpoint.logger.isEnabledFor(5):
                Endpoint.logger.log(5, f"Services for {self.id}: {services} (loading_content={self._loading_content})")
            return services

    @property
    def content(self) -> translation_content.Content|None:
        with self._contentLock:
            with self._translatorsLock:
                for translator in list(self._closed_translators.values()) + list(self._translators.values()):
                    if translator and (content := translator.content) is not None:
                        return content
                return None
            
    def loaded(self) -> bool:
        return self._loading_content == False

    def isType(self, clazz:str) -> bool:
        return self.jobType() == clazz
    
    def translator(self, worker:str, running_only:bool=False) -> translators.Translator|None:
        with self._translatorsLock:
            translator = self._translators.get(worker)
            if not translator and not running_only:
                translator = self._closed_translators.get(worker)
            return translator
        
    def status(self, worker:str|None=None) -> str:
        if self._loading_content:
            return STATUS_LOADING
        status = STATUS_NOT_STARTED
        if worker:
            translator = self.translator(worker)
            if translator is not None:
                if translator.running:
                    status = STATUS_RUNNING
                elif translator.onHold:
                    status = STATUS_ON_HOLD
                elif translator.timeExited:
                    status = STATUS_EXITED
        else:
            for translator in list(self._translators.values()) + list(self._closed_translators.values()):
                if translator:
                    if translator.running:
                        status = STATUS_RUNNING
                        break
                    if not translator.onHold and translator.timeExited:
                        status = STATUS_EXITED
                        break
                    if translator.onHold:
                        status = STATUS_ON_HOLD
        return status

    def summary(self, worker:str|None=None) -> dict:
        with self._translatorsLock:
            item = {FIELD_ID:self.id, 
                    FIELD_CLASS:self.jobType(),
                    FIELD_MAX_SERVICES:self.max_services,
                    FIELD_RUNNING:[x[0] for x in self._translators.items() if (x and x[1] is not None and (x[1].running or x[1].onHold))],
                    FIELD_STATUS:self.status(worker)}
            if self.translator_classes is not None:
                item[FIELD_SERVICES] = self.translator_classes
            lastWarning = {}
            latestIndex = {}
            latestContent = {}
            timeStarted = None
            timeExited = None
            if worker:
                translator = self.translator(worker)
                item[FIELD_SCOPE] = worker
                if translator is not None:
                    item[FIELD_CONTENT] = hasattr(translator, "_content")
                    item[FIELD_COMPLETION] = translator.completion
                    if translator.lastWarning:
                        lastWarning[worker] = str(translator.lastWarning)
                    latestIndex[worker] = translator.latestIndex
                    if translator.latestContent:
                        latestContent[worker] = str(translator.latestContent)
                    timeStarted = translator.timeStarted
                    timeExited = translator.timeExited
            else:
                retain_content = None
                if item[FIELD_STATUS] != STATUS_NOT_STARTED:
                    for entry in (self._translators | self._closed_translators).items():
                        if entry and entry[1]:
                            if hasattr(entry[1], "_content") or retain_content is None:
                                retain_content = hasattr(entry[1], "_content")
                            item[FIELD_COMPLETION] = entry[1].completion
                            if entry[1].lastWarning:
                                lastWarning[entry[0]] = str(entry[1].lastWarning)
                            latestIndex[entry[0]] = entry[1].latestIndex
                            if entry[1].latestContent:
                                latestContent[entry[0]] = str(entry[1].latestContent)
                            if not timeStarted or (entry[1].timeStarted and entry[1].timeStarted < timeStarted):
                                timeStarted = entry[1].timeStarted
                            if not timeExited or (entry[1].timeExited and entry[1].timeExited > timeExited):
                                timeExited = entry[1].timeExited
                if retain_content is not None:
                    item[FIELD_CONTENT] = retain_content
            if item[FIELD_STATUS] != STATUS_NOT_STARTED:
                item[FIELD_WARNING] = lastWarning
                item[FIELD_LATEST_INDEX] = latestIndex
                item[FIELD_LATEST_CONTENT] = latestContent
                item[FIELD_TIME_STARTED] = timeStarted
                item[FIELD_TIME_EXITED] = timeExited
            return item
       
    def description(self, worker:str|None=None) -> dict:
        with self._translatorsLock:
            item = self.summary(worker)
            if item[FIELD_STATUS] != STATUS_NOT_STARTED:
                lastScript = {}
                lastJson = {}
                if worker:
                    translator = self.translator(worker)
                    if translator is not None:
                        if translator.lastScript:
                            lastScript[worker] = translator.lastScript
                        if translator.lastJson:
                            lastJson[worker] = translator.lastJson
                else:
                    for entry in (self._translators | self._closed_translators).items():
                        if entry and entry[1]:
                            if entry[1].lastScript:
                                lastScript[entry[0]] = entry[1].lastScript
                            if entry[1].lastJson:
                                lastJson[entry[0]] = entry[1].lastJson
                item[FIELD_SCRIPT] = lastScript
                item[FIELD_JSON] = lastJson
            return item

    def initTranslator(self, worker:str, clazz:type, move_to:str|None=None) -> translators.Translator:
        """
        :raises ExclusiveAccessViolationError: if cannot acquire exclusive access to content because is already in use
        :raises AssertionError
        """
        self._loading_content = True
        new_translator = None
        with self._contentLock:
            content = None
            with self._translatorsLock:
                translator = self.translator(worker, running_only=True)
                if translator is not None:
                    if type(translator) != clazz:
                        content = translator.content
                        new_translator = clazz(self.source_language, self.target_language, content, debug=self.debug | {"service":worker})
                        translator.close()
                        translator = None
                        assert move_to
                        worker = move_to
                    else:
                        translator.reset(debug=self.debug | {"service":worker})
                        if move_to:
                            self._translators[move_to] = translator
                            self._translators[worker] = None
            if translator is None:
                if content is None:
                    for t in self._translators.values():
                        if t and t.content is not None:
                            content = t.content
                            break
                if content is None:
                    content = self._initializeContent()
                    if isinstance(content, translation_content.FileBasedContent): #FIXME this will need adaptation for Agents
                        content.read(self.id)
                translator = new_translator if new_translator else clazz(self.source_language, self.target_language, content, debug=self.debug | {"service":worker})
                self._translators[worker] = translator
            self._loading_content = False
            return translator
        
    async def initTranslatorAsync(self, event_loop, worker:str, clazz:type) -> translators.Translator:
        self._loading_content = True
        return await event_loop.run_in_executor(self.EXECUTOR, self.initTranslator, worker, clazz)

    def closeTranslator(self, worker:str):
        with self._translatorsLock:
            translator = self._translators.get(worker, None)
            if worker in self._translators:
                del self._translators[worker]
            if translator:
                translator.close(self.retain)
                self._closed_translators[worker] = translator
    
    @abstractmethod
    def _initializeContent(self) -> translation_content.Content:
        pass
    
class Idle (TranslateJob):
    """
    Translation job placeholder for idle services
    """

    def __init__(self, **_):
        super().__init__(**{FIELD_ID:""})
        
    def _initializeContent(self) -> translation_content.Content:
        raise NotImplementedError(str(type(self)) + " does not support Content")

class TestJob (TranslateJob):
    """
    Translation job class for automatic test jobs targeted to verify bot responsiveness
    """

    PD_COLUMN_ENGLISH_TEXT = "English"
    PD_COLUMN_GREEK_TEXT = "Greek"
    
    def __init__(self, **desc):
        super().__init__(**desc)
        if (content := desc.get(FIELD_CONTENT, None)) is not None:
            self._content = pd.read_json(io.StringIO(content), orient="split")
        else:
            self._content = pd.DataFrame([
                    {self.PD_COLUMN_ENGLISH_TEXT: self.date(), self.PD_COLUMN_GREEK_TEXT: ""},
                    {self.PD_COLUMN_ENGLISH_TEXT: self.time(), self.PD_COLUMN_GREEK_TEXT: ""}
                ], index=[0, 1])


    @staticmethod
    def date() -> str:
        return date.today().strftime("Today is %A, %d of %B %Y")
    
    @staticmethod
    def time() -> str:
        return datetime.now().strftime("and the time is %H:%M:%S.%f")
    
    def _initializeContent(self) -> translation_content.Content:
        return translation_content.Content( 
            self._content,
            self.PD_COLUMN_ENGLISH_TEXT,
            self.PD_COLUMN_GREEK_TEXT)
    
class UnitTestJob (TestJob):
    """
    Translation job class for dummy jobs used during unit testing. Should not be used by API end users.
    """

    pass

class SubtitlesJob (TranslateJob):
    """
    Translation job class for subtitles files in local storage
    """
    
    SIGNATURE = srt.Subtitle(0, timedelta(seconds=0), timedelta(seconds=2), "Υπότιτλοι μεταγλωττισμένοι από το TranslatePi")
    
    def _initializeContent(self) -> translation_content.Content:
        return translation_content.Subtitles(
            self.id,
            signature=self.SIGNATURE)

class HtmlJob (TranslateJob):
    """
    Translation job class for html files in local storage
    """
    
    SIGNATURE = translation_content.HtmlParagraph(original="Σελιδα μεταγλωττισμένη από το TranslatePi")
    
    def _initializeContent(self) -> translation_content.Content:
        return translation_content.HtmlPage(
            self.id,
            signature=self.SIGNATURE)

class EbookJob (TranslateJob):
    """
    Translation job class for epub files in local storage
    """
    
    SIGNATURE = translation_content.HtmlParagraph(original="Ebook μεταγλωττισμένο από το TranslatePi")
    
    def _initializeContent(self) -> translation_content.Content:
        return translation_content.Ebook(
            self.id,
            signature=self.SIGNATURE)

class JobClass (Enum):
    """
    Translation job factory
    
    Job class construction: JobClass().job(desc:dict) -> TranslateJob|None
    Job class construction from desc[FIELD_CLASS]: JobClass.jobFromDescription(desc:dict) -> TranslateJob|None
    """
    
    IDLE = Idle
    TEST = TestJob
    UNITTEST = UnitTestJob
    SUBTITLES = SubtitlesJob
    HTML = HtmlJob
    EBOOK = EbookJob
    
    def __str__(self):
        return self.value.jobType()
    
    def job(self, desc:dict) -> TranslateJob|None:
        return self.value(**desc)
    
    @staticmethod
    def descriptionFromJob(job:TranslateJob|None, worker:str) -> dict:
        if job is None:
            return {FIELD_ID:"", FIELD_CLASS:str(JobClass.IDLE)}
        return job.description(worker)
    
    @classmethod
    def jobFromDescription(cls, desc:dict) -> TranslateJob|None:
        try:
            return cls[desc[FIELD_CLASS].upper()].job(desc)
        except KeyError:
            return None
                   