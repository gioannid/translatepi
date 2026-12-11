from enum import Enum
from typing import Any, AsyncGenerator, Generator
from datetime import datetime
import asyncio
import threading
import logging
import pprint
from abc import ABC, abstractmethod
import random
from decimal import Decimal
import io
import json
import time
import sys
# project dependencies
import translation_content
import google_trans_new
# requirements
import browser_cookie3
import g4f.Provider, g4f.client, g4f.errors
import openai
from openai import AsyncOpenAI

import builtins
import inspect
import os
_original_print = builtins.print

def custom_print(*args, **kwargs):
    """
    A custom print function that adds caller information.
    """
    frame = inspect.currentframe()
    if frame is None:
        _original_print(*args, **kwargs)
        return

    # Go up one level to get the caller's frame
    caller_frame = frame.f_back
    if caller_frame is None:
        _original_print(*args, **kwargs)
        return

    filename = os.path.basename(caller_frame.f_code.co_filename)
    lineno = caller_frame.f_lineno
    function_name = caller_frame.f_code.co_name
    module_name = inspect.getmodule(caller_frame)
    
    # Get the module name without the full path
    if module_name:
        module_name = module_name.__name__
    else:
        # Fallback if getmodule doesn't find it (e.g., direct execution)
        module_name = filename.replace('.py', '')

    # Format the caller information
    caller_info = f"[{module_name}:{function_name}@{lineno}]"

    # Print the caller info followed by the original print arguments
    _original_print(caller_info, *args, **kwargs)

def enable_intercept_print():
    """Enables the custom print function."""
    builtins.print = custom_print

def disable_intercept_print():
    """Disables the custom print function, restoring the original."""
    builtins.print = _original_print

DEBUG_STREAM_CAP = None
PROMPT_VARIABLE_PREFIX = "["
PROMPT_VARIABLE_SUFFIX = "]"

class _AsyncTimedIterator:

    __slots__ = ('_iterator', '_timeout')

    def __init__(self, iterable, timeout):
        self._iterator = iterable.__aiter__()
        self._timeout = timeout

    async def __anext__(self):
        try:
            return await asyncio.wait_for(self._iterator.__anext__(), self._timeout)
        except TimeoutError:
            raise TimeoutError(f"Task not completed within {self._timeout} seconds") from None
        
class AsyncTimedIterable:

    __slots__ = ('_factory', )

    def __init__(self, iterable, timeout=None):
        self._factory = lambda: _AsyncTimedIterator(iterable, timeout)

    def __aiter__(self):
        return self._factory()

def getCookiesFromBrowser(url:str) -> list[dict]|None:
    browsers = [
        browser_cookie3.chrome,
        # browser_cookie3.chromium,
        # browser_cookie3.opera,
        # browser_cookie3.opera_gx,
        # browser_cookie3.brave,
        browser_cookie3.edge,
        # browser_cookie3.vivaldi,
        # browser_cookie3.firefox,
        # browser_cookie3.librewolf,
        # browser_cookie3.safari,
    ]
    for browser_fn in browsers:
        # if browser isn't installed browser_cookie3 raises exception
        # hence we need to ignore it and try to find the right one
        try:
            cookies = []
            cj = browser_fn(domain_name=url)
            for cookie in cj:
                cookies.append(cookie.__dict__)
            if len(cookies) == 0:
                return None
            return cookies
        except:
            continue

def parseCookies(cookiesText:str) -> list[dict]:
    cookies = []
    cl = cookiesText.split(";")
    for l in cl:
        if len(l) > 0 and l[0] == " ":
            l = l[1:]
        v = l.split("=", 1)
        if len(v) == 2:
            cookies.append({"name":v[0], "value":v[1]})
    return cookies

def cookiesText(cookies:list[dict]) -> str:
    text = []
    for cookie in cookies:
        name = cookie.get("name")
        value = cookie.get("value")
        if name and value:
            text.append(name + "=" + value)
    return "; ".join(text)

def unquote_prompt(clazz, prompt:str, clazzname:str="translator") -> str:
    translator_variable_prefix = PROMPT_VARIABLE_PREFIX + clazzname + "."
    while (translator_var_pos := prompt.find(translator_variable_prefix)) > -1:
        end = prompt.find(PROMPT_VARIABLE_SUFFIX, translator_var_pos)
        p = (prompt[ : translator_var_pos] + 
            getattr(clazz, prompt[translator_var_pos + len(translator_variable_prefix) : end]) +
            prompt[end + len(PROMPT_VARIABLE_SUFFIX) : ])
        prompt = p
    instructions = getattr(getattr(clazz, "content", None), "translation_instructions", "")
    return f"{prompt}\n{instructions}" if instructions else prompt


class RetryStrategy:

    LEVEL_SAME_RESOURCES = 2 ** 10
    LEVEL_SWITCH_PROXY = 2 ** 11
    LEVEL_SWITCH_PROVIDER = 2 ** 12
    LEVEL_COMPLETE = 2 **13
    LEVEL_ABORT = 2 ** 14
    FLAG_ROTATE = 1
    FLAG_RATE_LIMITED = 2
    FLAG_WAIT = 4
    MASK_BEHAVIOR = 2 ** 10 - 1
    MASK_LEVEL = ~ MASK_BEHAVIOR
    DEFAULT_MESSAGES = {
        LEVEL_SAME_RESOURCES: "retrying",
        LEVEL_SWITCH_PROXY: "trying to switch proxy",
        LEVEL_SWITCH_PROVIDER: "trying to switch provider",
        LEVEL_COMPLETE: "completed",
        LEVEL_ABORT: "aborting",
        FLAG_ROTATE: " (reuse current)",
        FLAG_RATE_LIMITED: ", rate limited",
        FLAG_WAIT: ", holding for a while"
    }

    @classmethod
    def SAME_RESOURCES(cls, rate_limited:bool=False, wait:bool=False, msg:str|None=None) -> "RetryStrategy":
        return RetryStrategy(cls.LEVEL_SAME_RESOURCES, False, rate_limited, wait, msg)

    @classmethod
    def SWITCH_PROXY(cls, rotate:bool=False, rate_limited:bool=False, wait:bool=False, msg:str|None=None) -> "RetryStrategy":
        return RetryStrategy(cls.LEVEL_SWITCH_PROXY, rotate, rate_limited, wait, msg)

    @classmethod
    def SWITCH_PROVIDER(cls, rotate:bool=False, rate_limited:bool=False, wait:bool=False, msg:str|None=None) -> "RetryStrategy":
        return RetryStrategy(cls.LEVEL_SWITCH_PROVIDER, rotate, rate_limited, wait, msg)

    @classmethod
    def COMPLETE(cls, msg:str|None=None) -> "RetryStrategy":
        return RetryStrategy(cls.LEVEL_COMPLETE, False, False, False, msg)

    @classmethod
    def ABORT(cls, rate_limited:bool=False, msg:str|None=None) -> "RetryStrategy":
        return RetryStrategy(cls.LEVEL_ABORT, False, rate_limited, False, msg)

    def __init__(self, level:int, rotate:bool=False, rate_limited:bool=False, wait:bool=False, msg:str|None=None):
        self.level = level
        self.message = msg or self.DEFAULT_MESSAGES.get(level & self.MASK_LEVEL, f"Level {level}")
        if rotate:
            self.level |= self.FLAG_ROTATE
            if msg is None:
                self.message += self.DEFAULT_MESSAGES[self.FLAG_ROTATE]
        if rate_limited:
            self.level |= self.FLAG_RATE_LIMITED
            if msg is None:
                self.message += self.DEFAULT_MESSAGES[self.FLAG_RATE_LIMITED]
        if wait:
            self.level |= self.FLAG_WAIT
            if msg is None:
                self.message += self.DEFAULT_MESSAGES[self.FLAG_WAIT]
    
    def same_resources(self) -> bool:
        return self.level & self.MASK_LEVEL == self.LEVEL_SAME_RESOURCES
    
    def switch_proxy(self) -> bool:
        return self.level & self.MASK_LEVEL == self.LEVEL_SWITCH_PROXY

    def switch_provider(self) -> bool:
        return self.level & self.MASK_LEVEL == self.LEVEL_SWITCH_PROVIDER
    
    def complete(self) -> bool:
        return self.level & self.MASK_LEVEL == self.LEVEL_COMPLETE

    def abort(self) -> bool:
        return self.level & self.MASK_LEVEL == self.LEVEL_ABORT
    
    def recycle(self) -> bool:
        return self.level & self.FLAG_ROTATE == self.FLAG_ROTATE

    def wait(self) -> bool:
        return self.level & self.FLAG_WAIT == self.FLAG_WAIT
    
    def rate_limited(self) -> bool:
        return self.level & self.FLAG_RATE_LIMITED == self.FLAG_RATE_LIMITED

    def __str__(self) -> str:
        return self.message
    

class ConnectionRejectedError (Exception):
    
    def __init__(self, retry_strategy:RetryStrategy, *, failure:str="Connection rejected"):
        """
        Raised if connection attempts were actively rejected for reasons presumed at least partly irrelevant to cookies (e.g. throttling based on requestor IP).
        Translator could retry using different connection resources like proxies and subsequently translation providers (if applicable).
        End user may try to overcome the problem by restarting translator at a later time, providing new proxies or even trying with new cookies.
        """
        self.timestamp = datetime.now()
        self.retry_strategy = retry_strategy
        super().__init__(failure + ", " + str(retry_strategy))
        
    def __str__(self):
        if self.__cause__ is not None:
            return f"{str(self.__cause__)}; {super().__str__()}"
        else:
            return super().__str__()

class CookiesRejectedError (ConnectionRejectedError):
    
    def __init__(self, supports_multiple_providers, *, failure:str="Cookies rejected"):
        """
        Raised if new cookies are necessary to continue translation.
        Translator should retry using different translation providers (if applicable). 
        Handling should be the same as ConnectionRejectedError, except for actively asking end user to provide new cookies before restarting translator.
        """
        super().__init__(RetryStrategy.SWITCH_PROVIDER() if supports_multiple_providers else RetryStrategy.ABORT(), failure=failure)


class Translator (ABC):

    FIELD_RETRY_TIME = "retry_time"
    FIELD_MAX_RETRIES_PER_MIN = "max_retries_per_min"
    FIELD_WATCHDOG_TIMER = "watchdog_timer"
    FIELD_MAX_LENGTH = "max_length"
    FIELD_PROMPT = "prompt"
    CONNECTION_TIMEOUT = 15
    RESETS_COUNT_MOVING_AVERAGE = 3

    lastDebug = None
    debugAvailable = threading.Condition()

    @classmethod
    def _stream(cls, translator, lock:threading.Condition, producer) -> Generator[str,None,None]:
        last = None
        y = 0
        if translation_content.LOGGER:
            translation_content.LOGGER.debug(f"Entering stream({producer})")
        while translator.running if translator else True:
            with lock:
                if translation_content.LOGGER:
                    translation_content.LOGGER.log(3, f"  acquired lock {lock}") # type: ignore
                lock.wait(1)
                if translation_content.DEBUG_CONSOLE:
                    print(f"  stream({producer}) waiting", end="", flush=True)
                if translation_content.LOGGER:
                    translation_content.LOGGER.log(3, "    woken up") # type: ignore
            if translation_content.DEBUG_CONSOLE:
                print(".", end="", flush=True)
            if last == (new := producer()):
                continue
            if new is not None and len(new) > 0:
                last = new
                d = f"Yielding {len(new)} bytes {y if DEBUG_STREAM_CAP else ''}"
                if translation_content.DEBUG_CONSOLE:
                    print()
                    print(d)
                if translation_content.LOGGER:
                    translation_content.LOGGER.log(logging.VERBOSE, d) # type: ignore
                yield new.replace("\n", "\r").replace("\r\r", "\r") + "\n"
                if DEBUG_STREAM_CAP:
                    y += 1
                    if y >= DEBUG_STREAM_CAP:
                        return
        if translation_content.LOGGER:
            translation_content.LOGGER.debug(f"Exited stream({producer})")
            
    @classmethod
    def streamDebug(cls) -> Generator[str,None,None]:
        yield from cls._stream(None, cls.debugAvailable, lambda: cls.lastDebug)
        
    @classmethod
    def default_configuration(cls) -> dict[str,int|float|str|list|dict|bool|None]:
        items = DEFAULT_CONFIGURATION_OPTIONS[cls.__name__].items()
        return ({k:v for k,v in items if (v is not None) and (not isinstance(v, set))} |
                {k:list(v) for k,v in items if isinstance(v, set)})

    def __init__(self,
                 source_language:str|None,
                 target_language:str,
                 content:translation_content.Content,
                 *,
                 debug:dict|str|None=None,
                 **params:dict
                ):
        assert target_language, "Target language must be specified"
        self.source_language = source_language
        self.target_language = target_language
        self._content = content
        if debug is None:
            self.debug = dict()
        elif isinstance(debug, str):
            self.debug = json.loads(debug.replace("'", '"'))
        else:
            self.debug = debug
        self.retry_time:float = params.get(self.FIELD_RETRY_TIME, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_RETRY_TIME]) # type: ignore
        self.max_retries_per_min:float = params.get(self.FIELD_MAX_RETRIES_PER_MIN, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MAX_RETRIES_PER_MIN]) # type: ignore
        self.watchdog_timer:float = params.get(self.FIELD_WATCHDOG_TIMER, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_WATCHDOG_TIMER]) # type: ignore
        self.max_length:int = params.get(self.FIELD_MAX_LENGTH, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MAX_LENGTH]) # type: ignore
        self.running = False
        self.timeStarted = None
        self.timeExited = None
        self.lastScript = None
        self.lastJson = None
        self.lastWarning = None
        self.latestIndex = None
        self.latestContent = None
        self.scriptAvailable = threading.Condition()
        self.contentAvailable = threading.Condition()
        self.debugId = self.debug.get("id", content.description()) + "@" + (self.debug['service'] if 'service' in self.debug else str(id(self)))
        self._statusChange = threading.RLock()
        self._interrupt = threading.Event()
        self._completion = None
        self._onHold = False
        self._reset = False
        self.onDebug(f"New {type(self).__name__} #{str(id(self))} created{' for ' + self.debug['service'] if 'service' in self.debug else ''}")

    def __str__(self) -> str:
        return f"{self.debugId} (#{str(id(self))})"

    @property
    def content(self) -> translation_content.Content|None:
        return self._content if hasattr(self, "_content") else None
        
    @property
    def completion(self) -> dict|None:
        if self.content is not None:
            self._completion = self.content.completion()
        return self._completion
        
    @property
    def onHold(self) -> bool:
        with self._statusChange:
            if not hasattr(self, "_onHold"):
                return False
            if self._onHold and self.running:
                raise AssertionError("Found Translator.onHold while running!")
            return self._onHold

    def reset(self, debug:dict|None=None) -> None:
        """
        :raises EOFError: if translator could not initialize because it has already been closed
        :raises PermissionError: if translator could not initialize because of its current state. Should try again after a while.
        """
        with self._statusChange:
            if not hasattr(self, "_onHold"):
                raise EOFError("Translator cannot be reset after having been closed")
            if self.running:
                raise PermissionError("Translator cannot be reset while translation still running")
            self._reset = True
        self._onHold = False
        self.retry_time = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_RETRY_TIME]
        self.max_retries_per_min = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MAX_RETRIES_PER_MIN]
        self.watchdog_timer = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_WATCHDOG_TIMER]
        self.max_length:int = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MAX_LENGTH]
        if debug is not None:
            self.debugId = debug.get("id", self._content.description()) + "@" + (debug['service'] if 'service' in debug else str(id(self)))
            self.debug = debug
        self.onDebug(f"{type(self).__name__} #{str(id(self))} reset{' for ' + self.debug['service'] if 'service' in self.debug else ''}")
            
    def configuration(self) -> dict:
         config = {
            self.FIELD_RETRY_TIME: self.retry_time,
            self.FIELD_MAX_RETRIES_PER_MIN: self.max_retries_per_min,
            self.FIELD_WATCHDOG_TIMER: self.watchdog_timer
            }
         if DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MAX_LENGTH] is not None:
             config[self.FIELD_MAX_LENGTH] = self.max_length
         return config

    def configure(self, params:dict) -> None:
        with self._statusChange:
            self._reset = False
        self.retry_time = params.get(self.FIELD_RETRY_TIME, self.retry_time)
        self.max_retries_per_min = params.get(self.FIELD_MAX_RETRIES_PER_MIN, self.max_retries_per_min)
        self.watchdog_timer = params.get(self.FIELD_WATCHDOG_TIMER, self.watchdog_timer)
        self.max_length = params.get(self.FIELD_MAX_LENGTH, self.max_length)

    def onDebug(self, text:str) -> None:
        Translator.lastDebug = text
        if translation_content.LOGGER:
            translation_content.LOGGER.debug(f"debug({self.debugId}): {text}")
        with self.debugAvailable:
            self.debugAvailable.notify()
        
    def onOutput(self, *, script:str|None=None, json:dict|None=None, warning:BaseException|None=None) -> None:
        if warning:
            self.lastWarning = warning
            if translation_content.LOGGER:
                if (isinstance(warning, ConnectionAbortedError) or
                    isinstance(warning, ConnectionRejectedError)):
                    translation_content.LOGGER.warning(warning)
                else:
                    translation_content.LOGGER.warning(warning, exc_info=1) # type: ignore
        if json:
            self.lastJson = json
            script = pprint.pformat(json, compact=True)
        if script:
            self.lastScript = script
            if translation_content.LOGGER:
                translation_content.LOGGER.log(logging.VERBOSE, f"output({self.debugId}): {script}") # type: ignore
            with self.scriptAvailable:
                self.scriptAvailable.notify()
            
    def onPersist(self, index:Any=None, text:str|None=None) -> None:
        if index is not None:
            self.onDebug(f"onPersist({self.debugId}): {index}: {text}")
        with self.contentAvailable:
            self.contentAvailable.notify()
        self._content.onPersist(index)
            
    def serialize(self) -> str:
        return self._content.serialize() if hasattr(self, "_content") else ""

    def streamScript(self) -> Generator[str,None,None]:
        yield from self._stream(self, self.scriptAvailable, lambda: self.lastScript)

    def streamContent(self) -> Generator[str,None,None]:
        yield from self._stream(self, self.contentAvailable, self.serialize)

    async def onBotReset(self, refusal:str, unrelated_to_content:bool) -> RetryStrategy:
        await self.closeConversation()
        now = datetime.now()
        self.bot_resets.append(now)
        if len(self.bot_resets) > self.RESETS_COUNT_MOVING_AVERAGE:
            self.bot_resets.pop(0)
        first = self.bot_resets[0]
        count = len(self.bot_resets)
        rate = count / (now - first).total_seconds() if count >= self.RESETS_COUNT_MOVING_AVERAGE else 0.0
        if unrelated_to_content:
            self.onDebug(f"{refusal} ({rate * 60.0} failures per min), holding on for {self.retry_time} sec...")
            await asyncio.sleep(self.retry_time)
        else:
            self.onDebug(refusal)
        if self.max_retries_per_min < 0.1 or rate < self.max_retries_per_min / 60.0:
            return RetryStrategy.SAME_RESOURCES()
        else:
            self.onDebug(f"{refusal} ({rate * 60.0} failures per min): more than {self.max_retries_per_min}, escalating")
            return RetryStrategy.SWITCH_PROXY()

    def onRejection(self, retry_strategy:RetryStrategy, rejection_reason:str|None) -> RetryStrategy:
        return retry_strategy

    def supports_multiple_providers(self) -> bool:
        return False
    
    def next_provider(self, retry_strategy:RetryStrategy, rejection_reason:str|None) -> bool:
        return False
    
    def tokens_per_letter(self) -> float:
        return 0.65
    
    def tokens(self, text:str|None) -> int:
        return int(len(text) * self.tokens_per_letter()) if text else 0
    
    def _open_batch(self, count_recurrent) -> translation_content.Batch|None:
        """
        :raises ExclusiveAccessViolationError: if a new batch cannot be opened because exclusive access is activated and content is already being used
        """
        return self._content.open_batch(self, count_recurrent, max_length=self.max_length // 2)
    
    def _shuffle_proxies(self, proxies:list[str|None]|None) -> list[str|None]|None:
        if not proxies:
            return None
        first_proxy = random.randrange(len(proxies))
        return proxies[first_proxy:] + proxies[:first_proxy]
    
    async def _run(self, cookies:list[dict]|None, proxies:list[str|None]|None, log_file:str|None) -> int:
        self.latestActivityTime = datetime.now()
        self.bot_resets = []
        if cookies and proxies:
            self.onOutput(warning=RuntimeWarning("Both cookies and proxies are configured!"))
        next_proxies = self._shuffle_proxies(proxies)
        proxy = next_proxies.pop(0) if next_proxies else None
        resources_strategy = RetryStrategy.SAME_RESOURCES()
        done = 0
        bot = None
        batch = None
        last_rejection = None
        count_recurrent = True
        outcome = "failure"
        self._content.onStartTranslation(self.source_language, self.target_language, self._interrupt.is_set)
        try:
            if debug_abort := self.debug.get("DEBUG_SIMULATE_CONNECTION_ABORT_UPON_INTERRUPT"):
                self.onDebug(f"DEBUG_SIMULATE_CONNECTION_ABORT_UPON_INTERRUPT is on, will simulate {debug_abort} when interrupted during conversation")
            if self.debug.get("DEBUG_SIMULATE_BLANK_RESPONSE"):
                self.onDebug("DEBUG_SIMULATE_BLANK_RESPONSE is on")
            if self._interrupt.is_set() and (not debug_abort) and (not self.debug.get("DEBUG_SIMULATE_CONNECTION_REFUSAL_UPON_INTERRUPT")):
                self._interrupt.clear()
                raise InterruptedError("Requested translation interrupt")
            batch = self._open_batch(count_recurrent)
            count_recurrent = True
            while batch is not None:
                index = None
                try:
                    if (datetime.now() - self.latestActivityTime).total_seconds() > self.watchdog_timer:
                        self.latestActivityTime = datetime.now()
                        last_rejection = "Translator inactive for too long"
                        if self.supports_multiple_providers():
                            resources_strategy = RetryStrategy.SWITCH_PROVIDER()
                            await self.closeConversation()
                            bot = None
                        else:    
                            raise ConnectionRejectedError(RetryStrategy.ABORT(), failure=last_rejection)
                    if not bot:
                        if not resources_strategy.same_resources():
                            resources_strategy = self.onRejection(resources_strategy, str(last_rejection))
                        if not resources_strategy.same_resources():
                            count_recurrent = False
                            self.bot_resets = []
                            if (resources_strategy.switch_proxy() and resources_strategy.recycle()) and next_proxies is not None:
                                next_proxies.append(proxy)
                            if resources_strategy.switch_provider() or (not next_proxies):
                                if not self.next_provider(resources_strategy, str(last_rejection)):
                                    raise ConnectionRejectedError(RetryStrategy.ABORT(), failure=str(last_rejection))
                                else:
                                    next_proxies = self._shuffle_proxies(proxies)
                            else:
                                reason = ((str(last_rejection) + ": ") if last_rejection else "") + "Switching to next proxy"
                                if resources_strategy.recycle():
                                    self.onDebug(reason + ", reusing current one")
                                else:
                                    self.onDebug(reason)
                            proxy = next_proxies.pop(0) if next_proxies else None
                        else:
                            count_recurrent = not resources_strategy.rate_limited()
                        if resources_strategy.wait():
                            self.onDebug(f"Holding on for {self.retry_time} sec...")
                            await asyncio.sleep(self.retry_time)
                        bot = await self.startConversation(cookies=cookies, proxy=proxy)
                        resources_strategy = RetryStrategy.SAME_RESOURCES()
                    assert batch.content is not None
                    self.onDebug(f"Processing next {len(batch)} not translated items, in range {batch.content.index.min()} - {batch.content.index.max()}...")
                    async for index, text in self.translate(batch, log_file):
                        entry = self._content.enter_translation(index, text)
                        self.latestIndex = index
                        self.latestContent = text
                        self.latestActivityTime = datetime.now()
                        if entry:
                            self.onPersist(int(index) if isinstance(index, Decimal) else index, entry)
                            done += 1
                        if self._interrupt.is_set() and (not debug_abort) and (not self.debug.get("DEBUG_SIMULATE_CONNECTION_REFUSAL_UPON_INTERRUPT")):
                            self._interrupt.clear()
                            raise InterruptedError(f"Requested translation interrupt at #{index}")
                except TimeoutError as e:
                    self.onOutput(warning=e)
                    resources_strategy = RetryStrategy.SWITCH_PROXY(rotate=True)
                    await self.closeConversation()
                    bot = None
                    index = -1 # Do not try with skimmed batch, use new one
                except (ConnectionResetError, ConnectionAbortedError) as e:
                    if e.errno is not None and e.errno >= 0:
                        self._content.offensive_content(e.errno)
                    self.onOutput(warning=e)
                    last_rejection = e
                    if type(e) is ConnectionResetError:
                        if e.__cause__ is not None:
                            e = e.__cause__
                        resources_strategy = await self.onBotReset(str(e), True)
                    else:
                        resources_strategy = await self.onBotReset(f'Continuing translation, potentially offensive item around #{e.errno} ("{self._content.original(e.errno) if e.errno and e.errno >= 0 else ""}")', False)
                    bot = None
                except ConnectionRejectedError as e:
                    resources_strategy = e.retry_strategy
                    if resources_strategy.complete():
                        batch.close()
                        break
                    if e.__cause__ is not None:
                        last_rejection = e.__cause__
                    self.onOutput(warning=e)
                    if resources_strategy.abort():
                        raise
                    await self.closeConversation()
                    bot = None
                    index = -1 # Do not try with skimmed batch, use new one
                    
                if index is not None:
                    batch.close()
                    batch = self._open_batch(count_recurrent)
                    count_recurrent = True
                elif not batch.skim_offensive_content(0.3):
                    batch.close()
                    resources_strategy = await self.onBotReset("Bot has stopped providing translations", True)
                    bot = None
                    batch = self._open_batch(count_recurrent)
                    count_recurrent = True
            outcome = "success"
            return done
        except (InterruptedError, asyncio.CancelledError):
            outcome = "cancelled"
            raise
        finally:
            try:
                if batch:
                    batch.close()
                self.onDebug(f"Exiting translation after {done} done items")
                await self.closeConversation()
            except (InterruptedError, asyncio.CancelledError):
                outcome = "cancelled"
                raise
            except BaseException:
                outcome = "failure"
                raise
            finally:
                self._content.onTranslationResult(outcome)

    async def start(self, *,
                    cookies:list[dict]|None=None,
                    proxies:list[str|None]|None=None,
                    log_file:str|None=None) -> int:
        """
        :raises CookiesRejectedError: if new cookies are necessary to continue translation
        :raises ConnectionRejectedError: if connection attempt to service was actively rejected for reasons probably irrelevant to cookies
        :raises ExclusiveAccessViolationError: if a new batch cannot be opened because exclusive access is activated and content is already being used
        :raises PermissionError: if translator could not be started because of its current state. Should try again after a while.
        :raises EOFError: if translator could not be started because it has already been closed or not properly configured
        :raises InterruptedError: if translator was interrupted by invoking interrupt()
        """
        with self._statusChange:
            if not hasattr(self, "_onHold"):
                raise EOFError("Translator cannot (re)start after having been closed")
            if self.running:
                raise PermissionError("Translator cannot (re)start while translation still running")
            if self._reset:
                raise EOFError("Translator cannot (re)start after reset() without configure()")
            self._interrupt.clear()
            self._onHold = False
            self.running = True
        self.timeStarted = datetime.now()
        try:
            return await self._run(cookies, proxies, log_file)
        except ConnectionRejectedError:
            with self._statusChange:
                self.running = False
                self._onHold = True
            raise
        finally:
            with self._statusChange:
                self.running = False
            self.timeExited = datetime.now()

    def interrupt(self):
        self.onDebug("User interrupting translation!")
        self._interrupt.set()

    def close(self, retain:bool=False):
        """
        :raises PermissionError: if translator could not be closed because of its current state. Should try again after a while.
        """
        with self._statusChange:
            if self.running:
                raise PermissionError("Translator cannot close while translation still running")
            del self._onHold
            if not retain:
                del self._content

    @abstractmethod
    async def startConversation(self, *,
                                cookies:list[dict]|None=None,
                                proxy:str|None=None) -> bool:
        """
        :raises CookiesRejectedError: if new cookies are necessary to achieve connection
        :raises ConnectionRejectedError: if connection attempt to service was actively rejected for reasons probably irrelevant to cookies
        :raises ConnectionResetError: if any other Exception occurred during connection attempt, such as connection was not established within CONNECTION_TIMEOUT seconds. Should try again after a while.
        """
        return False

    @abstractmethod
    async def translate(self, batch:translation_content.Batch, log_file:str|None) -> AsyncGenerator[tuple[Any,str],None]:
        """
        :raises CookiesRejectedError: if new cookies are necessary to continue engaging service
        :raises ConnectionRejectedError: if connection attempt to service was actively rejected for reasons probably irrelevant to cookies
        :raises ConnectionAbortedError: if service refused to continue or actively terminated the conversation. Should close running conversation and start a new one, potentially skipping the item during translation of which the error happened (ConnectionAbortedError.errno).
        :raises EOFError: if cannot translate because translator has been closed
        :raises TimeoutError: if service did not respond within CONNECTION_TIMEOUT seconds. Should close running conversation and start a new one.
        :raises ConnectionResetError: if any other Exception occurred during conversation. Should close running conversation and start a new one after a while.
        """        
        yield -1, ""

    async def closeConversation(self) -> None:
        pass

    @staticmethod
    def log_json_lines_human_readable(log, text):
        """
        Writes JSON lines to the log file, decoding Unicode escapes for human readability.
        """
        for line in text.splitlines():
            if line.strip():
                try:
                    obj = json.loads(line)
                    log.write(json.dumps(obj, ensure_ascii=False, indent=2))
                    log.write("\n")
                except Exception:
                    log.write(line + "\n")
        log.write("\n")


class UppercaseTranslator (Translator):

    DEBUG_SIMULATED_TRANSLATION_DELAY = 0.01

    def onOutput(self, *, script:str|None=None, json:dict|None=None, warning:BaseException|None=None) -> None:
        pass

    async def startConversation(self, *,
                                cookies:list[dict]|None=None,
                                proxy:str|None=None) -> bool:
        self.onDebug(f"Using dummy UppercaseTranslator with delay={self.DEBUG_SIMULATED_TRANSLATION_DELAY}; received {len(cookies) if cookies else 0} cookies and proxy={proxy}, engaging no actual translation service")
        return True

    async def translate(self, batch:translation_content.Batch, _:str|None) -> AsyncGenerator[tuple[Any,str],None]:
        for e in batch.compound_entries_blocks(max_length=self.max_length // 2):
            self.onDebug(e)
            await asyncio.sleep(self.DEBUG_SIMULATED_TRANSLATION_DELAY)
            translation = e.upper()
            for index, text in translation_content.IndexedEntries(translation):
                self.onDebug(f"Uppercase #{index}: {text}")
                yield index, text
            

class StdIOTranslator(Translator):

    def __init__(self,
                 source_language: str | None,
                 target_language: str,
                 content: translation_content.Content,
                 *,
                 debug: dict | None = None,
                 **params: dict):
        super().__init__(source_language, target_language, content, debug=debug, **params)
        self._input_done = asyncio.Event()
        self._input_buffer = []

    async def startConversation(self, *,
                               cookies: list[dict] | None = None,
                               proxy: str | None = None) -> bool:
        return True  # No active connection needed

    async def closeConversation(self) -> None:
        self._input_done.set()

    async def translate(self, batch: translation_content.Batch, _: str | None) -> AsyncGenerator[tuple[Any, str], None]:
        text_to_translate = "\n".join(batch.compound_entries())
        self.onOutput(script=f"Text to translate:\n{text_to_translate}")
        print("Enter translation (blank line to signal end):", flush=True)
        translated_text = await self._read_stdin()
        if not translated_text:
            raise ConnectionAbortedError(None, "Translation input was cancelled or empty")
        self.onOutput(script=f"Read from stdin:\n{translated_text}")
        for index, text in translation_content.IndexedEntries(translated_text.replace(r"\n", "\n")):
            yield index, text

    async def _read_stdin(self) -> str:
        """Read from stdin line by line until empty line"""
        self._input_done.clear()
        self._input_buffer = []
        
        def input_thread():
            try:
                while not self._input_done.is_set():
                    line = sys.stdin.readline()
                    if not line:  # EOF
                        break
                    line = line.strip()
                    if not line:
                        break
                    self._input_buffer.append(line)
                self._input_done.set()
            except Exception as e:
                self.onOutput(warning=e)
                self._input_done.set()

        input_task = asyncio.create_task(asyncio.to_thread(input_thread))
        try:
            async with asyncio.timeout(self.watchdog_timer):
                await self._input_done.wait()
        except asyncio.TimeoutError:
            self.onDebug(f"Input timed out after {self.watchdog_timer} seconds")
            raise TimeoutError(f"No input received within {self.watchdog_timer} seconds")
        finally:
            if not input_task.done():
                input_task.cancel()
        return "\n".join(self._input_buffer)

    def onOutput(self, *, script:str|None=None, json:dict|None=None, warning:BaseException|None=None) -> None:
        if warning:
            self.lastWarning = warning
            if translation_content.LOGGER:
                if (isinstance(warning, ConnectionAbortedError) or
                    isinstance(warning, ConnectionRejectedError)):
                    translation_content.LOGGER.warning(warning)
                else:
                    translation_content.LOGGER.warning(warning, exc_info=1) # type: ignore
        if script:
            self.lastScript = script
            if translation_content.LOGGER:
                translation_content.LOGGER.log(logging.DEBUG, f"output({self.debugId}): {script}") # type: ignore
            with self.scriptAvailable:
                self.scriptAvailable.notify()


class OpenAITranslator (Translator):
    DEBUG_SIMULATE:bool = False
    DEBUG_SIMULATE_RATE_LIMIT:bool = False
    FIELD_API_KEY = "api_key"
    FIELD_MODEL = "model"
    FIELD_TEMPERATURE = "temperature"
    FIELD_ENDPOINT = "endpoint"
    
    def __init__(self,
                 source_language:str|None,
                 target_language:str,
                 content:translation_content.Content,
                 *,
                 debug:dict|None=None,
                 **params:dict
                ):
        """
        :raises AssertionError: if parameters carry inconsistent values
        """
        if source_language is None:
            source_language = ""
        super().__init__(source_language, target_language, content, debug=debug, **params)
        self._api_key:dict = params.get(self.FIELD_API_KEY, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_API_KEY]) # type: ignore
        self.model:str = params.get(self.FIELD_MODEL, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MODEL]) # type: ignore
        self.prompt:str = params.get(self.FIELD_PROMPT, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PROMPT]) # type: ignore
        self.temperature:float = params.get(self.FIELD_TEMPERATURE, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_TEMPERATURE]) # type: ignore
        self.endpoint:str = params.get(self.FIELD_ENDPOINT, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_ENDPOINT]) # type: ignore
        self._current_key = 0
        self._client = None

    def reset(self, debug:dict|None=None) -> None:
        super().reset(debug)
        self.prompt = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PROMPT]
        self.model = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MODEL]
        self.temperature = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_TEMPERATURE]
        self.endpoint = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_ENDPOINT]
        self._api_key = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_API_KEY]
        self._current_key = 0

    def configuration(self) -> dict:
        config = super().configuration() | {
            self.FIELD_PROMPT: self.prompt,
            self.FIELD_MODEL: self.model,
            self.FIELD_TEMPERATURE: self.temperature,
            self.FIELD_ENDPOINT: self.endpoint,
            self.FIELD_API_KEY: self._api_key
            }
        return config

    def configure(self, params:dict) -> None:
        super().configure(params)
        self.prompt = params.get(self.FIELD_PROMPT, self.prompt) or self.prompt
        if self.FIELD_MODEL in params:
             self.model = params[self.FIELD_MODEL]
        self.temperature = params.get(self.FIELD_TEMPERATURE, self.temperature) or self.temperature
        if self.FIELD_ENDPOINT in params:
             self.endpoint = params[self.FIELD_ENDPOINT]
        if self.FIELD_API_KEY in params and params[self.FIELD_API_KEY] != self._api_key:
             self._api_key = params[self.FIELD_API_KEY]
             self._current_key = 0

    def _create_messages(self, englishText: str) -> list[dict]:
        return [
            {"role": "system", "content": unquote_prompt(self, self.prompt)},
            {"role": "user", "content": englishText}
        ]

    def supports_multiple_providers(self) -> bool:
        return True
    
    def next_provider(self, retry_strategy:RetryStrategy, rejection_reason:str|None) -> bool:
        self._current_key += 1
        if self._current_key >= len(self._api_key):
            if retry_strategy.recycle():
                self._current_key = 0
            else:
                return False
        reason = ((str(rejection_reason) + ": ") if rejection_reason else "") + "Switching to next API key"
        if retry_strategy.recycle():
            self.onDebug(reason + ", will reuse current one")
        else:
            self.onDebug(reason)
        return True
    
    @property
    def api_key(self) -> str:
        return self._api_key[self._current_key] if len(self._api_key) > 0 else "none"
    
    async def startConversation(self, *,
                                cookies:list[dict]|None=None,
                                proxy:str|None=None) -> bool:
        """
        :raises CookiesRejectedError: if new cookies are necessary to achieve connection
        :raises ConnectionRejectedError: if connection attempt to service was actively rejected
        :raises ConnectionResetError: if any other Exception occurred during connection attempt
        """
        try:
            if not self._client:
                if self.DEBUG_SIMULATE:
                    self.onDebug("DEBUG_SIMULATE is on, will simulate usage of OpenAI-compatible API")
                self._client = AsyncOpenAI(
                    api_key=self.api_key,
                    base_url=self.endpoint or None
                )
                self.onDebug(f"OpenAI-compatible API client initialized (endpoint={self.endpoint}, api_key={self.api_key})")
            return True
        except openai.OpenAIError as e:
             raise ConnectionRejectedError(RetryStrategy.ABORT(), failure=f"Failed to initialize OpenAI-compatible API client: {str(e)}") from e
        except Exception as e:
            raise ConnectionResetError(f"Failed to initialize OpenAI-compatible API client: {str(e)}") from e

    async def closeConversation(self) -> None:
        if self._client:
            await self._client.close()
            self._client = None

    async def translate(self, batch:translation_content.Batch, log_file:str|None) -> AsyncGenerator[tuple[Any,str],None]:
        """
        :raises CookiesRejectedError: if API key is rejected
        :raises ConnectionRejectedError: if connection attempt to service was actively rejected
        :raises ConnectionAbortedError: if bot refused to continue or actively terminated the conversation
        :raises EOFError: if cannot translate because translator has been closed
        :raises TimeoutError: if service did not respond within timeout
        :raises ConnectionResetError: if any other Exception occurred during conversation
        :raises ValueError: if model is required but not provided
        """
        log = open(datetime.now().strftime(log_file), 'w', encoding='utf8') if log_file and not self.DEBUG_SIMULATE else None
        index = None
        try:
            englishText = "\n".join(batch.compound_entries(max_length=self.max_length // 2))
            messages = self._create_messages(englishText)
            assert self._client, "No active connection to provider!"
            async with asyncio.timeout(self.watchdog_timer):
                if self.DEBUG_SIMULATE:
                    translation = englishText.upper()
                else:
                    response = await self._client.chat.completions.create(
                        model=self.model,
                        messages=messages, # type: ignore
                        temperature=self.temperature,
                        max_tokens=int(self.max_length * self.tokens_per_letter())
                    )
                    if log:
                        log.write(pprint.pformat(messages))
                        log.write("\n")
                        log.write(pprint.pformat(response))
                        log.write("\n\n")
                    if not response.choices or not response.choices[0].message.content:
                        raise ConnectionAbortedError(batch.first_index, "No translation received in response")
                    translation = response.choices[0].message.content.strip()
                self.onOutput(script=translation)
                for index, text in translation_content.IndexedEntries(translation):
                    yield index, text
                if self.DEBUG_SIMULATE_RATE_LIMIT and index:
                    raise NotImplementedError("DEBUG mode, Rate limit simulation")
        except asyncio.TimeoutError:
            raise TimeoutError(f"Provider did not respond within {self.watchdog_timer} seconds")
        except (openai.AuthenticationError, openai.BadRequestError) as e:
            raise CookiesRejectedError(False, failure=f"Invalid API key or authentication failure: {str(e)}")
        except (openai.RateLimitError, NotImplementedError):
            raise ConnectionRejectedError(RetryStrategy.SWITCH_PROVIDER(rotate=True, rate_limited=True, wait=True))
        except openai.APIConnectionError as e:
            raise ConnectionRejectedError(RetryStrategy.ABORT(), failure=f"API connection error (check endpoint?): {str(e)}") from e
        except ValueError as e: # Catch the ValueError raised above
             raise e
        except ConnectionAbortedError:
            raise
        except Exception as e:
            raise ConnectionResetError(f"OpenAI-compatible API translation failed ({type(e).__name__}): {str(e)}") from e
        finally:
            if log:
                log.close()


class OpenAIBatchTranslator (OpenAITranslator):

    DEBUG_RETAIN_ARTIFACTS:bool = False
    DEBUG_USE_ONLY_RETAINED:bool = False
    FIELD_PURGE_LEFTOVERS = "purge_leftovers"

    def __init__(self,
                 source_language:str|None,
                 target_language:str,
                 content:translation_content.Content,
                 *,
                 debug:dict|None=None,
                 **params:dict
                ):
        """
        :raises AssertionError: if parameters carry inconsistent values
        :raises ExclusiveAccessViolationError: if cannot acquire exclusive access to content because is already in use
        """
        super().__init__(source_language, target_language, content, debug=debug, **params)
        self.purge_leftovers:bool = params.get(self.FIELD_PURGE_LEFTOVERS, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PURGE_LEFTOVERS]) # type: ignore
        content.set_exclusive_user(self)

    def reset(self, debug:dict|None=None) -> None:
        super().reset(debug)
        self.purge_leftovers = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PURGE_LEFTOVERS]

    def configuration(self) -> dict:
        return super().configuration() | {
            self.FIELD_PURGE_LEFTOVERS: self.purge_leftovers
            }

    def configure(self, params:dict) -> None:
        super().configure(params)
        self.purge_leftovers = params.get(self.FIELD_PURGE_LEFTOVERS, self.purge_leftovers)

    def supports_multiple_providers(self) -> bool:
        return False

    def next_provider(self, retry_strategy:RetryStrategy, rejection_reason:str|None) -> bool:
        return False
    
    def _open_batch(self, count_recurrent) -> translation_content.Batch|None:
        """
        :raises ExclusiveAccessViolationError: if a new batch cannot be opened because exclusive access is activated and content is already being used
        """
        return self._content.open_batch(self, count_recurrent=False, batch_size=len(self._content), repeat=0)

    async def translate(self, batch:translation_content.Batch, log_file:str|None) -> AsyncGenerator[tuple[Any, str], None]:
        """
        :raises CookiesRejectedError: if API key is rejected
        :raises ConnectionRejectedError: if connection attempt to service was actively rejected, or to signal batch completion
        :raises ConnectionAbortedError: if bot refused to continue or actively terminated the conversation
        :raises EOFError: if cannot translate because translator has been closed
        :raises TimeoutError: if service did not respond within timeout
        :raises ConnectionResetError: if any other Exception occurred during conversation
        """
        index = None
        try:
            log = open(datetime.now().strftime(log_file), 'w', encoding='utf8') if log_file else None
            if self.purge_leftovers:
                self.onDebug("purge_leftovers is on, will try to delete all past batches and batch files")
            applicable_batch = None
            applicable_input_file = False
            applicable_output_file = False
            filename = self._content.description() + " @ "
            assert self._client, "No active connection to OpenAI!"
            
            after = None
            applicable_batch = None
            if log:
                log.write("Existing batches:\n")
            items = 0
            while True:
                existing_batches = await self._client.batches.list(after=after) # type: ignore
                for existing_batch in existing_batches.data:
                    items += 1
                    try:
                        if self.purge_leftovers:
                            try:
                                await self._client.batches.cancel(existing_batch.id) # FIXME when API supports proper deletion for finished batches
                                action = "; request to cancel"
                            except Exception as e:
                                action = "; failed to cancel: " + str(e)
                        elif (existing_batch.metadata["description"].startswith(filename) and # type: ignore
                                ((not applicable_batch) or
                                existing_batch.metadata["description"] > applicable_batch.metadata["description"])): # type: ignore
                            applicable_batch = existing_batch
                            action = "; reusing"
                        else:
                            action = ""
                    except Exception:
                        action = "; failed to evaluate"
                    if log:
                        log.write(f"  {existing_batch.id}: {existing_batch.status} ({existing_batch.metadata}, input={existing_batch.input_file_id}, output={existing_batch.output_file_id}, errored={existing_batch.error_file_id}){action}\n")
                if not existing_batches.has_next_page():
                    break
                after = existing_batches.next_page_info().params["after"] # type: ignore
            self.onDebug(str(items) + " existing batches in total")

            if log:
                log.write("Existing files:\n")
            after = None
            items = 0
            existing_files = []
            while True:
                files = await self._client.files.list(after=after) # type: ignore
                existing_files.extend(files.data)
                if not files.has_next_page():
                    break
                after = files.next_page_info().params["after"] # type: ignore
            for existing_file in existing_files:
                items += 1
                if self.purge_leftovers:
                    try:
                        await self._client.files.delete(existing_file.id)
                        action = "; deleted"
                    except Exception as e:
                        action = "; failed to delete: " + str(e)
                elif (applicable_batch and 
                        (applicable_batch.input_file_id == existing_file.id or 
                        applicable_batch.output_file_id == existing_file.id or
                        applicable_batch.error_file_id == existing_file.id)):
                    if applicable_batch.output_file_id == existing_file.id:
                        applicable_output_file = True
                    elif applicable_batch.input_file_id == existing_file.id:
                        applicable_input_file = True
                    action = "; still in use"
                else:
                    action = ""
                if log:
                    log.write(f"  {existing_file.id}: {existing_file.filename} ({existing_file.bytes} bytes, {existing_file.purpose}){action}\n")
            self.onDebug(str(items) + " existing files in total")

            if applicable_batch and applicable_batch.status in ["completed", "failed", "expired", "cancelled"] and not applicable_output_file:
                self.onDebug(f"Output file {applicable_batch.output_file_id} for completed batch not found, starting new batch")
                applicable_batch = None
            elif applicable_batch and not applicable_input_file:
                self.onDebug(f"Input file {applicable_batch.input_file_id} for non completed batch not found, starting new batch")
                applicable_batch = None
            elif applicable_batch:
                self.onDebug(f"Reusing batch {applicable_batch.id} ({applicable_batch.status}) with input file {applicable_batch.input_file_id} and/or output file {applicable_batch.output_file_id}")

            translations = []
            batch_status = None
            if applicable_batch is None and not self.DEBUG_USE_ONLY_RETAINED:
                batch_input = []
                description = filename + datetime.now().strftime("%Y%m%d-%H%M%S")
                for englishText in batch.compound_entries_blocks(max_length=self.max_length // 2):
                    i, _ = translation_content.Content.parseEntry(englishText)
                    assert i != -1, "Content parsing has failed"
                    index = i
                    batch_input.append({
                        "custom_id": f"{description} #{index}",
                        "method": "POST",
                        "url": "/v1/chat/completions",
                        "body": {
                            "model": self.model,
                            "messages": self._create_messages(englishText)
                        }
                    })
                if log:
                    log.write("New input file:\n")
                    for i, entry in enumerate(batch_input):
                        log.write(f"Entry {i}:\n")
                        log.write(json.dumps(entry, indent=2))
                        log.write("\n\n")
                        if i % 10 == 0:  # Yield every 10 entries
                            await asyncio.sleep(0)
                batch_input_io = io.BytesIO()
                for entry in batch_input:
                    batch_input_io.write((json.dumps(entry) + "\n").encode('utf-8'))
                batch_input_io.seek(0)
                batch_input_file = await self._client.files.create(
                    file=batch_input_io,
                    purpose="batch"
                )
                if log:
                    log.write(str(batch_input_file))
                    log.write("\n")
                if self.DEBUG_SIMULATE:
                    for input in batch_input:
                        translations.append({
                            "response": {
                                "body": {
                                    "choices": [{
                                        "message": {
                                            "content": input["body"]["messages"][1]["content"].upper()
                                        }
                                    }]
                                }
                            }
                        })
                        await asyncio.sleep(UppercaseTranslator.DEBUG_SIMULATED_TRANSLATION_DELAY)
                    batch_status = type('dummy', (), {'input_file_id': batch_input_file.id, 'output_file_id': None})()
                else:
                    applicable_batch = await self._client.batches.create(
                        input_file_id=batch_input_file.id,
                        endpoint="/v1/chat/completions",
                        completion_window="24h",
                        metadata={"description": description}
                    )

            failure = None
            if applicable_batch:
                if log:
                    log.write("Applicable batch:\n")
                    log.write(pprint.pformat(applicable_batch))
                    log.write("\n")
                start_time = time.time()
                while True:
                    batch_status = await self._client.batches.retrieve(applicable_batch.id)
                    self.onDebug(f"Batch status: {batch_status.status}")
                    if batch_status.status == "expired" or time.time() - start_time > self.watchdog_timer:
                        failure = ConnectionRejectedError(RetryStrategy.ABORT(), failure=f"OpenAI batch job timed out after {self.watchdog_timer} seconds")
                    elif batch_status.status == "cancelled":
                        failure = ConnectionRejectedError(RetryStrategy.ABORT(), failure="OpenAI batch job was cancelled")
                    if batch_status.status in ["completed", "cancelled", "expired"]:
                        if not batch_status.output_file_id:
                            raise failure or ConnectionRejectedError(RetryStrategy.ABORT(), failure="No results available")
                        results = await self._client.files.content(batch_status.output_file_id)
                        if log:
                            log.write("Output file:\n")
                            self.log_json_lines_human_readable(log, results.text)
                        translations = [json.loads(line) for line in results.text.splitlines() if line.strip()]
                        break
                    elif batch_status.status == "failed":
                        raise ConnectionRejectedError(RetryStrategy.ABORT(), failure="OpenAI batch job failed validation")
                    elif batch_status.status in ["cancelling", "validating", "in_progress", "finalizing"]:
                        await asyncio.sleep(self.retry_time)
                        continue
                    else:
                        raise ConnectionAbortedError(None, f"Unknown batch status: {batch_status.status}")

            for line in translations:
                translation = line["response"]["body"]["choices"][0]["message"]["content"]
                for index, text in translation_content.IndexedEntries(translation):
                    yield index, text
            if failure:
                raise failure

            if not self.DEBUG_RETAIN_ARTIFACTS:
                try:
                    await self._client.files.delete(batch_status.input_file_id) # type: ignore
                    self.onDebug("Deleted input file " + batch_status.input_file_id) # type: ignore
                except Exception as e:
                    self.onOutput(warning=e)
                if batch_status.output_file_id: # type: ignore
                    try:
                        await self._client.files.delete(batch_status.output_file_id) # type: ignore
                        self.onDebug("Deleted output file " + batch_status.output_file_id) # type: ignore
                    except Exception as e:
                        self.onOutput(warning=e)
            raise ConnectionRejectedError(RetryStrategy.COMPLETE(), failure="No more translated items")

        except (openai.AuthenticationError, openai.BadRequestError):
            raise CookiesRejectedError(False, failure="Invalid OpenAI API key")
        except openai.RateLimitError:
            raise ConnectionRejectedError(RetryStrategy.ABORT(), failure="OpenAI rate limit exceeded")
        except openai.NotFoundError as e:
            raise ConnectionRejectedError(RetryStrategy.ABORT(), failure="File not found: " + str(e))
        except (ConnectionRejectedError, ConnectionAbortedError):
            raise
        except Exception as e:
            raise ConnectionResetError(index, str(e))
        finally:
            if log:
                log.close()


class GeminiTranslator(OpenAITranslator):
    """
    A translator class that uses the Gemini API through its OpenAI-compatible endpoint.
    Inherits from OpenAITranslator and overrides the model and endpoint configuration
    via different parameters in DEFAULT_CONFIGURATION_OPTIONS.
    """


class TranslategemmaTranslator(OpenAITranslator):
    """
    A translator class that uses the Translategemma model through an OpenAI-compatible endpoint.
    """
    def __init__(self,
                 source_language: str | None,
                 target_language: str,
                 content: translation_content.Content,
                 *,
                 debug: dict | None = None,
                 **params: dict
                 ):
        super().__init__(source_language, target_language, content, debug=debug, **params)
        
        # Resolve language codes using google_trans_new.LANGUAGES if names are provided
        languages = dict((v, k) for k, v in google_trans_new.LANGUAGES.items())
        
        src_lang = (self.source_language or "").lower()
        if src_lang in google_trans_new.LANGUAGES:
            self.source_lang_code = src_lang
        else:
            self.source_lang_code = languages.get(src_lang, "en")
            
        tgt_lang = (self.target_language or "").lower()
        if tgt_lang in google_trans_new.LANGUAGES:
            self.target_lang_code = tgt_lang
        else:
            self.target_lang_code = languages.get(tgt_lang, "el")

    def _create_messages(self, englishText: str) -> list[dict]:
        return [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "source_lang_code": self.source_lang_code,
                        "target_lang_code": self.target_lang_code,
                        "text": englishText
                    }
                ]
            }
        ]


class Gpt4FreeTranslator (Translator):

    FIELD_PROVIDERS = "providers"
    FIELD_MODELS = "models"

    def __init__(self,
                 source_language:str|None,
                 target_language:str,
                 content:translation_content.Content,
                 *,
                 debug:dict|None=None,
                 **params:dict
                ):
        """
        :raises ImportError: if provider could not be found
        :raises AssertionError: if parameters carry inconsistent values
        """
        if source_language is None:
            source_language = ""
        super().__init__(source_language, target_language, content, debug=debug, **params)
        self.prompt:str = params.get(self.FIELD_PROMPT, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PROMPT]) # type: ignore
        self.provider_names:list[str] = params.get(self.FIELD_PROVIDERS, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PROVIDERS]) # type: ignore
        self.models:list[str] = params.get(self.FIELD_MODELS, DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MODELS]) # type: ignore
        assert len(self.provider_names) == len(self.models), f"Different count of providers {str(self.provider_names)} and respective models {str(self.models)}"
        self.access_token = None # FIXME
        self._next_providers:list = list(self.provider_names) 
        self._next_models:list = list(self.models)
        self.initProvider()

    def reset(self, debug:dict|None=None) -> None:
        super().reset(debug)
        self.prompt = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PROMPT]
        self.provider_names = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_PROVIDERS]
        self.models = DEFAULT_CONFIGURATION_OPTIONS[type(self).__name__][self.FIELD_MODELS]
        self._next_providers = list(self.provider_names)
        self._next_models:list = list(self.models)
        self.initProvider()

    def configuration(self) -> dict:
        return super().configuration() | {
            self.FIELD_PROMPT: self.prompt,
            self.FIELD_PROVIDERS: self.provider_names,
            self.FIELD_MODELS: self.models
            #"access_token": self.access_token
            }

    def configure(self, params:dict) -> None:
        """
        :raises ImportError: if provider could not be found
        :raises AssertionError: if parameters carry inconsistent values
        """
        super().configure(params)
        self.prompt = params.get(self.FIELD_PROMPT, self.prompt) or self.prompt
        self.models = params.get(self.FIELD_MODELS, self.models)
        #self.access_token = params.get("access_token", self.access_token)
        initialize = False
        if self.FIELD_MODELS in params and self.models != params[self.FIELD_MODELS]:
            self.onDebug(f"Configuring new models: {params[self.FIELD_MODELS]}")
            self.models = params[self.FIELD_MODELS]
            initialize = True
        if self.FIELD_PROVIDERS in params and self.provider_names != params[self.FIELD_PROVIDERS]:
            self.onDebug(f"Configuring new providers: {params[self.FIELD_PROVIDERS]}")
            self.provider_names = params[self.FIELD_PROVIDERS]
            initialize = True
        if initialize:
            assert len(self.provider_names) == len(self.models), f"Different count of providers {str(self.provider_names)} and respective models {str(self.models)}"
            self._next_providers = list(self.provider_names)
            self._next_models:list = list(self.models)
            self.initProvider()
        
    def blank_provider(self, clazz):
        try:
            cache = clazz._resetable_cache_
            self.onDebug("Restoring " + clazz.__name__)
        except AttributeError:
            self.onDebug("Backing up " + clazz.__name__)
            clazz._resetable_cache_ = clazz.__dict__.copy()
            return clazz
        for key in [key for key in clazz.__dict__ if key not in cache and key != "_resetable_cache_"]:
            delattr(clazz, key)
        for key, value in cache.items():
            try:
                setattr(clazz, key, value)
            except AttributeError:
                pass
        return clazz

    def supports_multiple_providers(self) -> bool:
        return True
    
    def initProvider(self):
        """
        :raises ImportError: if provider could not be found
        :raises AssertionError: if no providers are available
        """
        assert len(self._next_providers) > 0, "Run out of providers to initialize"
        self.onDebug(f"Initializing provider, model: first out of {self._next_providers}, {self._next_models}")
        next_provider = self._next_providers.pop(0)
        self.provider = None
        self._current_provider = next_provider
        self._current_model = self._next_models.pop(0) or ""

    def onRejection(self, retry_strategy:RetryStrategy, rejection_reason:str|None) -> RetryStrategy:
        if not retry_strategy.same_resources():
            self.provider = None
        return super().onRejection(retry_strategy, rejection_reason)

    def next_provider(self, retry_strategy:RetryStrategy, rejection_reason:str|None) -> bool:
        if len(self._next_providers) == 0:
            return False
        reason = ((str(rejection_reason) + ": ") if rejection_reason else "") + "Switching to next provider"
        if retry_strategy.recycle():
            self._next_providers.append(self._current_provider)
            self._next_models.append(self._current_model)
            self.onDebug(reason + ", reusing current one")
        else:
            self.onDebug(reason)
        self.initProvider()
        return True
    
    async def startConversation(self, *,
                                cookies:list[dict]|None=None,
                                proxy:str|None=None) -> bool:
        self.cookies = {x["name"]: x["value"] for x in cookies} if cookies else {}
        self.messages = []
        self.proxy = proxy
        self.onDebug(f"Restarting conversation with {len(self.cookies)} cookies and proxy={proxy}")
        return True
    
    async def translate(self, batch:translation_content.Batch, log_file:str|None) -> AsyncGenerator[tuple[int|Decimal,str],None]:
        """
        :raises CookiesRejectedError: if new cookies are necessary to achieve response
        :raises ConnectionRejectedError: if no connection attempt to service can be done because all providers are considered inactive
        :raises ConnectionAbortedError: if bot refused to continue or actively terminated the conversation. Should close running conversation and start a new one, potentially skipping the item during translation of which the error happened (ConnectionAbortedError.errno).
        :raises EOFError: if cannot translate because translator has been closed
        :raises TimeoutError: if bot did not respond within CONNECTION_TIMEOUT seconds. Should close running conversation and start a new one.
        :raises ConnectionResetError: if any other Exception occurred during conversation. Should close running conversation and start a new one after a while.
        """
        enable_intercept_print()
        for englishText in batch.compound_entries_blocks(max_length=self.max_length // 2):
            prompt = unquote_prompt(self, self.prompt) + '\n' + englishText
            refusal = None
            while len(past_messages := '\n'.join([x["content"] for x in self.messages])) >= self.max_length // 2:
                self.messages.pop(0)
                self.messages.pop(0)
            self.messages.append({"role": "user", "content": prompt})
            index = None
            lastResponse = None
            whole_response = ""
            try:
                reasoning = ""
                self.onDebug(f"Past messages: {len(past_messages)} chars, conversation: {str(self.messages)}")
                if not self.provider:
                    if self._current_provider:
                        self.provider = g4f.client.AsyncClient(
                            provider=self.blank_provider(getattr(
                                g4f.Provider, 
                                self._current_provider))
                        )
                    else:
                        self.provider = g4f.client.AsyncClient()
                response = ""
                whole_response = ""
                async for lastResponse in AsyncTimedIterable(self.provider.chat.completions.stream(
                    model=self._current_model,
                    messages=self.messages,
                    cookies=self.cookies,
                    access_token=self.access_token,
                    proxy=self.proxy, # type: ignore
                ), self.CONNECTION_TIMEOUT):
                    if self._interrupt.is_set() and (debug_abort := self.debug.get("DEBUG_SIMULATE_CONNECTION_ABORT_UPON_INTERRUPT")):
                        self._interrupt.clear()
                        raise Exception(debug_abort)
                    try:
                        text = lastResponse.choices[0].delta.content
                        if text is not None and not self.debug.get("DEBUG_SIMULATE_BLANK_RESPONSE"):
                            if isinstance(text, str):
                                response += text
                                whole_response += text
                            elif isinstance(text, g4f.providers.response.Reasoning):
                                reasoning += str(text)
                            else:
                                self.onOutput(warning=Exception(f"Received content of type {type(text).__name__}: {str(text)}"))
                        self.onOutput(script=response)
                        entries = translation_content.IndexedEntries(response, skip_last=True)
                        for index, t in entries:
                            yield index, t
                        response = entries.remainder()
                    except KeyError:
                        self.onOutput(json=lastResponse)
                if not lastResponse:
                    refusal = "Bot refused to proceed to translation"
                else:
                    index, t = self._content.parseEntry(response, reverse=True)
                    if index == -1:
                        refusal = "Bot aborted the translation"
                    else:
                        yield index, t
                        self.messages.append({"role": "assistant", "content": whole_response})
                if refusal is not None:
                    raise ConnectionAbortedError(index, refusal).with_traceback(None)
            except TimeoutError:
                raise TimeoutError("Bot response timed out")
            except (g4f.errors.MissingAuthError, RuntimeError) as e:
                raise CookiesRejectedError(True) from e
            except (g4f.errors.RateLimitError, g4f.errors.ResponseStatusError) as e:
                e.__context__ = None
                raise ConnectionRejectedError(RetryStrategy.SWITCH_PROXY()) from e
            except Exception as e:
                raise ConnectionResetError(index) from e
            finally:
                disable_intercept_print()
                if reasoning:
                    self.onDebug("Chain of thought: " + reasoning)
                if log_file != None:
                    with open(datetime.now().strftime(log_file), 'w', encoding='utf8') as f:
                        if lastResponse:
                            f.write(pprint.pformat(lastResponse))
                            f.write('\n')
                        if hasattr(self, "messages"):
                            f.write(str(self.messages))
                        f.write('\n')
                        if reasoning:
                            f.write("Chain of thought: " + reasoning)
                        f.write(whole_response)
            
    def _open_batch(self, count_recurrent) -> translation_content.Batch|None:
        """
        :raises ExclusiveAccessViolationError: if a new batch cannot be opened because exclusive access is activated and content is already being used
        """
        return self._content.open_batch(self, count_recurrent, max_length=self.max_length // 2, repeat=0)

    async def closeConversation(self) -> None:
        if hasattr(self, "messages"):
            del self.messages
        if hasattr(self, "cookies"):
            del self.cookies


class GoogleTranslator (Translator):

    def __init__(self,
                 source_language:str|None,
                 target_language:str,
                 content:translation_content.Content,
                 *,
                 debug:dict|None=None,
                 **params:dict
                ):
        """
        :raises AssertionError: if parameters carry inconsistent values
        """
        super().__init__(source_language, target_language, content, debug=debug, **params)
        self.bot = None
        languages = dict((v,k) for k,v in google_trans_new.LANGUAGES.items())
        self.source_lang_code = languages[source_language.lower()] if (source_language and source_language.lower() in languages.keys()) else "auto"
        self.target_lang_code = languages[target_language.lower()]

    async def startConversation(self, *,
                                cookies:list[dict]|None=None,
                                proxy:str|None=None) -> bool:
        self.bot = google_trans_new.google_translator(proxies={"http": proxy, "https": proxy} if proxy else None)
        return True

    async def translate(self, batch:translation_content.Batch, log_file:str|None) -> AsyncGenerator[tuple[int|Decimal,str],None]:
        """
        :raises EOFError: if cannot translate because translator has been closed
        :raises TimeoutError: if bot did not respond within CONNECTION_TIMEOUT seconds. Should close running conversation and start a new one.
        :raises ConnectionAbortedError: if bot refused to continue or actively terminated the conversation. Should close running conversation and start a new one, potentially skipping the item during translation of which the error happened (ConnectionAbortedError.errno).
        :raises ConnectionResetError: if any other Exception occurred during conversation. Should close running conversation and start a new one after a while.
        """
        log = open(datetime.now().strftime(log_file), 'w', encoding='utf8') if log_file else None
        try:
            for englishText in batch.compound_entries_blocks(quoted=False, max_length=self.max_length // 2):
                self.onDebug(englishText)
                index = None
                try:
                    assert self.bot, "No active connection to Google Translator!"
                    translation = await self.bot.translate(englishText, self.target_lang_code, self.source_lang_code)
                    if log:
                        log.write(pprint.pformat(englishText))
                        log.write("\n")
                        log.write(pprint.pformat(translation))
                        log.write("\n")
                        log.write("\n")
                    translation = translation.replace("|: ", "|:")
                    translation = translation.replace(": |", ":|")
                    self.onOutput(script=translation)
                    for index, text in translation_content.IndexedEntries(translation):
                        yield index, text
                except google_trans_new.TranslationError as e:
                    raise ConnectionAbortedError(index, str(e))
                except TimeoutError:
                    raise TimeoutError("Bot response timed out") from None
                except Exception as e:
                    raise ConnectionResetError(index) from e
        finally:
            if log:
                log.close()
            
    async def closeConversation(self) -> None:
        if self.bot:
            await self.bot.close()
            self.bot = None
 
    
DEFAULT_BOT_PROMPT:str = f"Translate following [translator.source_language] text to [translator.target_language], \
retaining the position of the tokens surrounded by {translation_content.Content.INDEX_PREFIX} and {translation_content.Content.INDEX_SUFFIX} \
exactly where they appear in the text with only numeric values (including negative and decimal ones) in-between. \
Give no explanations whatsoever, provide only the translation itself. \
Retain people's names (starting with Capital letter) in original language."
DEFAULT_BOT_PROMPT_NO_INDICES:str = f"Translate following [translator.source_language] text to [translator.target_language], \
retaining people's names (starting with Capital Letter) in original language. \
Give no explanations whatsoever, provide only the translation itself. Do not respond impersonating the user, or with multiple <|assistant|> tags."
DEFAULT_SYSTEM_PROMPT:str = 'The following is a conversation with an AI Large Language Model, called "assistant". \
Assistant has been trained to respond to user requests following exactly the guidelines provided and as accurately as possible. \
It does not include more text in the response than necessary.'
DEFAULT_WEBUI_ENDPOINT = "http://127.0.0.1:5000/api/v1/generate"
DEFAULT_RETRY_TIME:float = 30.0
DEFAULT_WATCHDOG_TIMER: float = 2.0 * 60

DEFAULT_CONFIGURATION_OPTIONS = {
    UppercaseTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                   Translator.FIELD_WATCHDOG_TIMER: DEFAULT_WATCHDOG_TIMER,
                                   Translator.FIELD_MAX_LENGTH: 20,
                                   Translator.FIELD_MAX_RETRIES_PER_MIN: 0}, 

    StdIOTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                               Translator.FIELD_WATCHDOG_TIMER: 300.0,
                               Translator.FIELD_MAX_LENGTH: 0,
                               Translator.FIELD_MAX_RETRIES_PER_MIN: 0},
    
    OpenAITranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                Translator.FIELD_WATCHDOG_TIMER: 10.0 * 60,
                                Translator.FIELD_MAX_RETRIES_PER_MIN: 32.0,
                                Translator.FIELD_MAX_LENGTH: 4500,
                                Translator.FIELD_PROMPT: DEFAULT_BOT_PROMPT,
                                OpenAITranslator.FIELD_API_KEY: [],
                                OpenAITranslator.FIELD_MODEL: "gpt-4o-mini",
                                OpenAITranslator.FIELD_TEMPERATURE: 0.8,
                                OpenAITranslator.FIELD_ENDPOINT: ""},

    OpenAIBatchTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                     Translator.FIELD_WATCHDOG_TIMER: 24.0 * 60 * 60,
                                     Translator.FIELD_MAX_RETRIES_PER_MIN: 0.0,
                                     Translator.FIELD_MAX_LENGTH: 8000,
                                     Translator.FIELD_PROMPT: DEFAULT_BOT_PROMPT,
                                     OpenAITranslator.FIELD_API_KEY: [],
                                     OpenAITranslator.FIELD_MODEL: "gpt-4o-mini",
                                     OpenAITranslator.FIELD_TEMPERATURE: 0.8,
                                     OpenAITranslator.FIELD_ENDPOINT: "",
                                     OpenAIBatchTranslator.FIELD_PURGE_LEFTOVERS: False},

    GeminiTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                Translator.FIELD_WATCHDOG_TIMER: 24.0 * 60 * 60,
                                Translator.FIELD_MAX_RETRIES_PER_MIN: 32.0,
                                Translator.FIELD_MAX_LENGTH: 4000,
                                Translator.FIELD_PROMPT: DEFAULT_BOT_PROMPT,
                                OpenAITranslator.FIELD_API_KEY: [],
                                OpenAITranslator.FIELD_MODEL: "gemini-2.5-flash",
                                OpenAITranslator.FIELD_TEMPERATURE: 0.8,
                                OpenAITranslator.FIELD_ENDPOINT: "https://generativelanguage.googleapis.com/v1beta/openai/"}, 

    TranslategemmaTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                        Translator.FIELD_WATCHDOG_TIMER: 10.0 * 60,
                                        Translator.FIELD_MAX_RETRIES_PER_MIN: 32.0,
                                        Translator.FIELD_MAX_LENGTH: 4500,
                                        Translator.FIELD_PROMPT: None,
                                        OpenAITranslator.FIELD_ENDPOINT: "http://localhost",
                                        OpenAITranslator.FIELD_MODEL: "translategemma",
                                        OpenAITranslator.FIELD_API_KEY: [],
                                        OpenAITranslator.FIELD_TEMPERATURE: 0.8},

    Gpt4FreeTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                  Translator.FIELD_WATCHDOG_TIMER: DEFAULT_WATCHDOG_TIMER,
                                  Translator.FIELD_MAX_LENGTH: 2000,
                                  Translator.FIELD_MAX_RETRIES_PER_MIN: 4.0,
                                  Translator.FIELD_PROMPT: DEFAULT_BOT_PROMPT,
                                  Gpt4FreeTranslator.FIELD_PROVIDERS: [None],
                                  Gpt4FreeTranslator.FIELD_MODELS: [None]},
                                  
    GoogleTranslator.__name__: {Translator.FIELD_RETRY_TIME: DEFAULT_RETRY_TIME,
                                Translator.FIELD_WATCHDOG_TIMER: DEFAULT_WATCHDOG_TIMER,
                                Translator.FIELD_MAX_LENGTH: 4500,
                                Translator.FIELD_MAX_RETRIES_PER_MIN: 0}

}

