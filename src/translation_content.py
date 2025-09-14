import sys
from typing import Generator, Iterable, Literal, Any, Generic, TypeVar
import os
import shutil
import io
import logging
import logging.handlers
import threading
from abc import ABC, abstractmethod
import copy
from datetime import datetime
import re
from sys import gettrace as sys_gettrace
from decimal import Decimal, InvalidOperation
import weakref
import tempfile
import time
import warnings
warnings.simplefilter(action='ignore', category=FutureWarning)
# project dependencies
import subtitles_utils
# requirements
import pandas as pd
import srt
from ebooklib import epub, ITEM_DOCUMENT
from bs4 import BeautifulSoup, NavigableString, Tag
import subprocess

DEBUG_READ_ONLY = False
DEBUG_OVERRIDE_BATCH_SIZE = None
DEBUG_OVERRIDE_REPEAT = None
DEBUG_CONTENT_CAP = None
DEBUG_CONTENT_CAP_OFFSET = 0
DEBUG_SIMULATE_TRANSLATION = False
DEBUG_CONSOLE = None
UNDER_DEBUGGING = sys_gettrace() is not None

LOGGING_VERBOSE_PLUS = 3
LOG_NAME = "translators"

logging.VERBOSE = 5 # type: ignore
logging.addLevelName(logging.VERBOSE, "VERBOSE") # type: ignore
LOGGER = None

pd.set_option('display.width', None)
pd.set_option('display.max_colwidth', None)

def initLogger(logger=None, debug_console:bool=False):
    if not logger:
        logger = logging.getLogger(LOG_NAME)
    global LOGGER
    LOGGER = logger
    global DEBUG_CONSOLE
    DEBUG_CONSOLE = debug_console


def _patched_EbookItem_get_content(self):
    return self.content or b''


class ExclusiveAccessViolationError (Exception):
    pass


class RateLimiter:
    def __init__(self, min_time):
        self._last_time = -min_time
        self._min_time = min_time
        self._lock = threading.Lock()

    def allowed(self) -> bool:
        with self._lock:
            current_time = time.time()
            if current_time - self._last_time >= self._min_time:
                self._last_time = current_time
                return True
            return False

    def reset(self):
        with self._lock:
            self._last_time = -self._min_time


class Batch:
    """ Non thread-safe """

    def __init__(self,
                    owner:"Content",
                    new:pd.DataFrame,
                    repeat:pd.DataFrame):
        self._owner = owner
        self._new = new
        self._repeat = repeat
        self._content = None
        
    @property
    def content(self) -> pd.DataFrame|None:
        if self._content is None and hasattr(self, "_repeat") and hasattr(self, "_new"):
            self._content = pd.concat([self._repeat, self._new])
        return self._content
    
    @property 
    def first_index(self) -> Any:
        return self._new.index[0] if hasattr(self, "_new") and len(self._new) > 0 else None
    
    def __len__(self) -> int:
        return len(self._new) if hasattr(self, "_new") else 0
    
    def repeating(self) -> int:
        return len(self._repeat) if hasattr(self, "_repeat") else 0
    
    def _check_for_recurring_failures(self):
        recurring = self._owner.translate.status.loc[(self._owner.translate.status & self._owner.MASK_ATTEMPTS) >= self._owner.MAX_ATTEMPTS_BEFORE_SKIPPING]
        if len(recurring):
            if LOGGER:
                LOGGER.info(f"Skipping {len(recurring)} recurring failures, in range {recurring.index.min()} - {recurring.index.max()}")
            self._owner.translate.status.loc[(self._owner.translate.status & self._owner.MASK_ATTEMPTS) >= self._owner.MAX_ATTEMPTS_BEFORE_SKIPPING] = recurring | self._owner.ENTRY_SKIPPED
            self._owner.translate.status.loc[(self._owner.translate.status & self._owner.MASK_ATTEMPTS) >= self._owner.MAX_ATTEMPTS_BEFORE_SKIPPING] &= ~self._owner.MASK_ATTEMPTS
    
    def skim_offensive_content(self, frac:float) -> bool:
        with self._owner._translateLock:
            skimall = max(int(len(self._new) * frac), 1)
            if skimall >= len(self._new):
                return False
            skimend = skimall // 2
            skimbeg = skimall - skimend
            skim = self._new.index[:skimbeg]
            if skimend > 0:
                skim = skim.union(self._new.index[-skimend:])
            self._repeat = self._repeat.iloc[0:0]
            for index in skim.values:
                status = self._owner._offensive_entry_status(index)
                assert(status)
                self._owner.translate.status.loc[index] = status & ~self._owner.ENTRY_TRANSLATING
                self._check_for_recurring_failures()
            self._new = self._new.drop(index=skim) # type: ignore
            self._content = self._new
            if LOGGER:
                LOGGER.debug(f"Skimmed batch to {len(self._new)} entries")
                if LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                    LOGGER.log(logging.VERBOSE, self._owner.translate.loc[self._new.index].apply(self._owner.translation_status_flags, axis=1)) # type: ignore
            return True
            
    def indexed_entries(self, max_length:int|None=None) -> Generator[tuple[Any,str],None,None]:
        batch = self.content
        if batch is None:
            raise EOFError("Batch is closed")
        if max_length is None:
            max_length = self._owner.hint_maximum_translation_length()
        for (index, original) in batch.iterrows():
            parts = Content.split_into_sentences(str(original[self._owner.columnOriginal]), max_length)
            count = len(parts)
            for p, part in enumerate(parts):
                if count > 1:
                    assert isinstance(index, int) or isinstance(index, Decimal) or isinstance(index, str), f"Unexpected index type: {type(index)}"
                    i = Decimal(index) + ((p + 1) * self._owner.PART_INCREMENT if p < count - 1 else self._owner.PART_LAST)
                else:
                    i = index
                yield (i, part)

    def compound_entries(self, quoted:bool|None=None, max_length:int|None=None) -> Generator[str,None,None]:
        for (i, part) in self.indexed_entries(max_length):
            yield self._owner.composeEntry(i, part, quoted=quoted)

    def compound_entries_blocks(self, quoted:bool|None=None, max_length:int|None=None) -> Generator[str,None,None]:
        blocks = []
        if not max_length:
            max_length = self._owner.hint_maximum_translation_length()
        for entry in self.compound_entries(quoted, max_length):
            block = "".join(blocks)
            if block and len(block) + len(entry) + 1 > max_length:
                yield block
                blocks = []
            blocks.append(entry)
        if blocks:
            yield "".join(blocks)
    
    def close(self):
        with self._owner._translateLock:
            if LOGGER:
                LOGGER.debug(f"Closing batch with {len(self._new)} entries")
                if LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                    LOGGER.log(logging.VERBOSE, self._owner.translate.loc[self._new.index].apply(self._owner.translation_status_flags, axis=1)) # type: ignore
            self._owner.translate.loc[self._new.index, 'status'] = self._owner.translate.loc[self._new.index, 'status'] & ~self._owner.ENTRY_TRANSLATING
            self._check_for_recurring_failures()
            self._owner.users -= 1
            del self._owner
            del self._new
            del self._repeat
            self._content = None

        
class Content:
    
    INDEX_PREFIX = "|:"
    INDEX_SUFFIX = ":|"
    QUOTE = '"'
    MARK_PREVIOUS_ITEMS_UPON_BOT_REFUSAL = 1
    COMPLETION_TRANSLATED = "translated"
    COMPLETION_SKIPPED = "skipped"
    COMPLETION_TOTAL = "total"
    MINIMUM_TRANSLATION_LENGTH_RATIO = 0.42
    PART_INCREMENT = Decimal("0.01")
    PART_LAST = 1 - PART_INCREMENT
        
    ENTRY_NEW                   = 0
    MASK_ATTEMPTS               = 2 ** 10 - 1
    ENTRY_TRANSLATING           = 2 ** 10
    ENTRY_PARTLY_TRANSLATED     = 2 ** 11
    ENTRY_TRANSLATED            = 2 ** 12
    ENTRY_SUSPECTED_OFFENDING   = 2 ** 13
    ENTRY_SKIPPED               = 2 ** 14
    ENTRY_MULTIPLE_OFFENDINGS   = 2 ** 15
    MAX_ATTEMPTS_BEFORE_SKIPPING = 4

    def __init__(self,
                 content:pd.DataFrame,
                 columnOriginal, 
                 columnTranslated,
                 skip:pd.Index|None=None,
                ):
        self._translateLock = threading.Lock()
        self._content = content
        self.columnOriginal = columnOriginal
        self.columnTranslated = columnTranslated
        self.maxIndex = content.index.max()
        self.translate = pd.DataFrame(index=content.index, columns=["status"]).fillna(self.ENTRY_NEW)
        if skip is not None:
            self.translate.loc[skip, "status"] |= self.ENTRY_SKIPPED
        self.default_repeat = DEBUG_OVERRIDE_REPEAT if DEBUG_OVERRIDE_REPEAT else 1
        self.default_batch_size = DEBUG_OVERRIDE_BATCH_SIZE if DEBUG_OVERRIDE_BATCH_SIZE else 10 
        if LOGGER:
            LOGGER.debug(f"New translation content: {type(self).__name__} within #{content.index.min()} - #{self.maxIndex}")
            if skip is not None:
                LOGGER.debug(f"Skipping {len(skip)} entries within #{skip.min()} - #{skip.max()}")
        self._not_translatable = content.loc[content.apply(self.is_not_translatable, axis=1)].index
        self.users = 0
        self.exclusive_user = None
        
    PATTERN_SENTENCE_SPLIT = re.compile(r'(?<!\w\.\w.)(?<![A-Z][a-z]\.)(?<=\.|\?)\s')
    PLACEHOLDER_NEWLINE = "<<<NEWLINE>>>"
    PLACEHOLDER_NBSP = "<<<NBSP>>>"

    @classmethod
    def split_into_sentences(cls, text:str, max_len:int|None=None) -> list[str]:
        if max_len and len(text) <= max_len:
            return [text]
        processed_text = text.replace("\n", cls.PLACEHOLDER_NEWLINE).replace("\xa0", cls.PLACEHOLDER_NBSP)
        sentences = [sentence.replace(cls.PLACEHOLDER_NEWLINE, "\n").replace(cls.PLACEHOLDER_NBSP, "\xa0")
                     for sentence in cls.PATTERN_SENTENCE_SPLIT.split(processed_text)]
        if max_len and sentences:
            grouped_sentences = []
            for sentence in sentences:
                if not grouped_sentences:
                    grouped_sentences = [sentence]
                else:
                    if len(grouped_sentences[-1]) + len(sentence) + 1 < max_len:
                        grouped_sentences[-1] += " " + sentence
                    else:
                        grouped_sentences.append(sentence)
            return grouped_sentences
        else:
            return sentences    

    @staticmethod
    def longest_common_substring(str1:str, str2:str) -> str:
        table = [[0] * (len(str2) + 1) for _ in range(len(str1) + 1)]
        longest = 0
        end_index = 0
        for i in range(1, len(str1) + 1):
            for j in range(1, len(str2) + 1):
                if str1[i - 1] == str2[j - 1]:
                    table[i][j] = table[i - 1][j - 1] + 1
                    if table[i][j] > longest:
                        longest = table[i][j]
                        end_index = i
                else:
                    table[i][j] = 0
        if longest == 0:
            return ""
        return str1[end_index - longest: end_index]

    @staticmethod
    def salt(index:Any) -> str:
        if not isinstance(index, int) or index < 0:
            return ""
        return str(9 - (index % 10))

    @classmethod
    def convert_to_curly_quotes(cls, string:str) -> str:
        string = re.sub(r'\b"',r'”',string)   # closing double on word    
        string = re.sub(r'"\b',r'“',string)   # opening double on word
        string = re.sub(r'\b\'',r'’',string)  # closing single on word
        string = re.sub(r'\'\b',r'‘',string)  # opening single on word
        string = re.sub(r'([^\w\d\s:])"',r'\1”',string)  # closing double on punctuation
        string = re.sub(r'([^\w\d\s:])\'',r'\1’',string) # closing single on punctuation
        if cls.QUOTE == '"':
            string = string.replace('"', "''") # isolated double
        return string

    @classmethod
    def composeEntry(cls, index:Any, content:str, quoted:bool|None=None) -> str:
        """
        :raises IndexError: if the invalid value -1 is used as index
        """
        if index == -1:
            raise IndexError(f"Index -1 is an invalid value", content).with_traceback(sys.exc_info()[2])
        i = str(index)
        #if quoted is None:
            #quoted = (i[0] != "-")
        c = (cls.QUOTE + cls.convert_to_curly_quotes(content) + cls.QUOTE) if quoted else cls.convert_to_curly_quotes(content)
        return cls.INDEX_PREFIX + cls.salt(index) + i + cls.INDEX_SUFFIX + c

    @classmethod
    def _indexValue(cls, line:str, strict=True) -> Decimal|int:
        if strict and cls.INDEX_SUFFIX not in line:
            return -1
        tokens = line.split(cls.INDEX_SUFFIX, 1)
        istr = tokens[0].lstrip()
        try:
            i = Decimal(istr)
            if (i % 1 == 0):
                return int(i) if i < 0 else int(istr[1:])
            else:
                return i
        except (ValueError, InvalidOperation):
            return -1

    LEN_INDEX_PREFIX = len(INDEX_PREFIX)
    LEN_INDEX_SUFFIX = len(INDEX_SUFFIX)
    
    @classmethod
    def _unquote(cls, line:str, end:int|None=None) -> str:
        text = s if (s := line.lstrip()) and s[0] == cls.QUOTE else line
        if not text:
            return ""
        if end is not None:
            end -= len(line) - len(text)
        if text[0] == cls.QUOTE: # or (text[0] == '«' and text[-1] == "»"):
            start = 1
            endquote = text.find(cls.QUOTE, 1)
            if endquote == -1:
                endquote = text.find('»', 1)
            if endquote > -1:
                end = endquote
        else:
            start = 0
        while end is not None and end > 1 and text[end - 1] == cls.INDEX_SUFFIX[-1] and text[end - 2] != cls.INDEX_SUFFIX[-2]:
            text = text[: end - 1]
            end -= 1
        return text[start : end]   

    @classmethod
    def parseEntry(cls, line:str, reverse:bool=False, index:Any=None) -> tuple[Decimal|int,str]:
        """
        :returns: (-1, "") if line cannot be properly parsed
        :raises IndexError: if index is specified but: not found or the invalid value -1 is used
        """
        if index != None:
            if index == -1:
                raise IndexError("Index -1 is an invalid value", line).with_traceback(sys.exc_info()[2])
            indexStart = 0
            start = 0
            i = -1
            while i != index:
                indexStart = line.find(cls.INDEX_PREFIX, start)
                if indexStart == -1:
                    raise IndexError(f"Index {index} not found", line)
                i = cls._indexValue(line[indexStart + cls.LEN_INDEX_PREFIX :])
                start = indexStart + cls.LEN_INDEX_PREFIX
            indexStart = line.find(cls.INDEX_SUFFIX, start) + cls.LEN_INDEX_SUFFIX
            start = indexStart
            while True:
                indexEnd = line.find(cls.INDEX_PREFIX, start)
                if indexEnd == -1:
                    indexEnd = len(line)
                elif index >= 0 and cls._indexValue(line[indexEnd + cls.LEN_INDEX_PREFIX :]) < 0:
                    start = indexEnd + cls.LEN_INDEX_PREFIX
                    continue
                return (i, 
                        cls._unquote(line[indexStart:], end=indexEnd - indexStart))
        elif reverse:
            end = None
            while True:
                indexEnd = line.rfind(cls.INDEX_SUFFIX, 0, end)
                if indexEnd == -1 or indexEnd > len(line) - cls.LEN_INDEX_PREFIX:
                    return -1, ""
                indexStart = line.rfind(cls.INDEX_PREFIX, 0, indexEnd)
                if (i := cls._indexValue(line[indexStart + cls.LEN_INDEX_PREFIX :])) < -1:
                    end = indexStart
                    continue
                if indexStart == -1 or i == -1:
                    return -1, ""
                return (i, 
                        cls._unquote(line[indexEnd + cls.LEN_INDEX_PREFIX :]))
        else:
            tokens = line.split(cls.INDEX_SUFFIX, 1)
            if len(tokens) < 2 or len(tokens[0]) <= cls.LEN_INDEX_PREFIX:
                return -1, ""
            else:
                indexStart = tokens[0].find(cls.INDEX_PREFIX)
                if indexStart == -1 or (i := cls._indexValue(tokens[0][indexStart + cls.LEN_INDEX_PREFIX :], strict=False)) < 0:
                    return -1, ""
                return (i, 
                        cls._unquote(tokens[1]))

    MAX_INDICES = 999
                    
    @classmethod
    def entryText(cls, entry:str|None) -> str:
        if entry is None:
            return ""
        text = entry
        i = 0
        for i in range(cls.MAX_INDICES):
            start = text.find(cls.INDEX_PREFIX)
            end = text.find(cls.INDEX_SUFFIX, start+1)
            if (start == -1) and (end == -1):
                break
            if end == -1:
                end = start + cls.LEN_INDEX_PREFIX
            elif start == -1:
                start = end
            text = text[:start] + text[end+cls.LEN_INDEX_SUFFIX:]
        if i >= cls.MAX_INDICES - 1 and LOGGER:
            LOGGER.error("entryText() eventually failed for " + entry)
        return text    
        
    @property
    def content(self) -> pd.DataFrame:
        return self._content
    
    @content.setter
    def content(self, new:pd.DataFrame):
        with self._translateLock:
            self._content = new
            del self.translate
    
    def __len__(self) -> int:
        return len(self.content)
    
    def description(self) -> str:
        return str(id(self))
    
    def _translation_status_flags(self, bitmask:int|None) -> str:
        if bitmask is None:
            return "None"
        active_flags = []
        for attr_name in dir(self):
            if attr_name.startswith("ENTRY_"):
                attr_value = getattr(self, attr_name)
                if bitmask & attr_value:
                    active_flags.append(attr_name)
        remainder = bitmask & self.MASK_ATTEMPTS
        active_flags.append(f"{remainder}x")
        return ", ".join(active_flags)
    
    def translation_status_flags(self, bitmask:int|pd.Series|None) -> str|pd.Series:
        if isinstance(bitmask, pd.Series):
            try:
                return self._translation_status_flags(bitmask['status']) # type: ignore
            except KeyError:
                return str(bitmask) +" (Warning: status fieldnot found)"
        return self._translation_status_flags(bitmask)

    def is_not_translatable(self, row:pd.Series) -> bool:
        return len(row[self.columnOriginal].strip()) == 0 # type: ignore

    def original(self, index:Any) -> str:
        _ = self.content
        if index not in self.translate.index:
            if LOGGER:
                LOGGER.debug(f"Cannot retrieve original content #{index}, index corrupted")
            return ""
        return str(self.content.loc[index, self.columnOriginal])
    
    def translation(self, index:Any) -> str:
        _ = self.content
        if index not in self.translate.index:
            if LOGGER:
                LOGGER.debug(f"Cannot retrieve translated content #{index}, index corrupted")
            return ""
        return str(self.content.loc[index, self.columnTranslated])
    
    @property
    def index(self) -> list[int]:
        return self.content.index.to_list()
    
    def hint_minimum_translation_length(self) -> int:
        return 3
    
    def hint_maximum_translation_length(self) -> int:
        return 2000
    
    def set_exclusive_user(self, exclusive_user):
        """
        :raises ExclusiveAccessViolationError: if cannot provide exclusive access to content because is already in use
        """
        with self._translateLock:
            user = self.exclusive_user() if self.exclusive_user else None
            if exclusive_user and user and user != exclusive_user:
                raise ExclusiveAccessViolationError("Content already in exclusive use by " + str(user))
            elif exclusive_user and not user and self.users > 0:
                raise ExclusiveAccessViolationError(f"Content already in use by {self.users} more users")
            elif exclusive_user is None:
                self.exclusive_user = None
            else:
                self.exclusive_user = weakref.ref(exclusive_user)
            
    def get_exclusive_user(self):
        with self._translateLock:
            return self.exclusive_user() if self.exclusive_user else None
        
    def _enter_translation(self, index, text:str, force:bool, status:int) -> bool:
        if not (self.translate.status.loc[index] & self.ENTRY_TRANSLATED) or force:
            if (not (status & self.ENTRY_PARTLY_TRANSLATED) and
                (len(text) < len(original := self.content.loc[index, self.columnOriginal]) * self.MINIMUM_TRANSLATION_LENGTH_RATIO) and 
                (len(original) > self.hint_minimum_translation_length())):
                    raise ConnectionAbortedError(index, f"Bot found hallucinating: {text} too short vs. {original}")
            self.content.loc[index, self.columnTranslated] = text
            self.translate.at[index, 'status'] = status
            if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS): # type: ignore
                LOGGER.log(LOGGING_VERBOSE_PLUS, f"New translation #{index}: {text}") # type: ignore
            return True
        elif LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
            LOGGER.log(logging.VERBOSE, f"Dropping redundant translation for {index} and status update {self.translation_status_flags(self.translate.status.loc[index])} -> {self.translation_status_flags(status)}") # type: ignore
        return False

    def enter_translation(self, index:int|Decimal, text:str, force:bool=False) -> str|None:
        """
        :raises ConnectionAbortedError: if translation is implausible (probable hallucination). Should close running conversation and start a new one, potentially skipping the item during translation of which the error happened (ConnectionAbortedError.errno).
        """
        original_index = index
        with self._translateLock:
            parted = isinstance(index, Decimal)
            first_part = ((fractional := index % 1) == self.PART_INCREMENT) if parted else None
            last_part = (fractional == self.PART_LAST) if parted else None # type: ignore
            index = int(index)
            if index not in self.translate.index:
                raise ConnectionAbortedError(index, f"Bot found hallucinating: Corrupted index {original_index} for {text}")
            status = self.translate.status.loc[index]
            if not (status & self.ENTRY_TRANSLATING):
                return None
            force = force or (status & self.ENTRY_PARTLY_TRANSLATED)
            if parted:
                oldtext = "" if first_part else str(self.content.loc[index, self.columnTranslated])
                newtext = oldtext + ("" if first_part else " ") + text
                status = (status & ~self.ENTRY_PARTLY_TRANSLATED | self.ENTRY_TRANSLATED if last_part else
                    status & ~self.ENTRY_TRANSLATED | self.ENTRY_PARTLY_TRANSLATED)
                if LOGGER and oldtext and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                    LOGGER.log(logging.VERBOSE, f"Appending\n{text}\nto\n{oldtext}\nstatus update {self.translation_status_flags(self.translate.status.loc[index])} -> {self.translation_status_flags(status)}") # type: ignore
                self._enter_translation(index, newtext, force, status)
                return newtext if last_part else None
            else:
                status = status | self.ENTRY_TRANSLATED
                starting_token = -2
                expected_pos = 0
                beginning_tokens = ""
                while starting_token < -1:
                    token = self.INDEX_PREFIX + str(starting_token) + self.INDEX_SUFFIX
                    if ((original := str(self.content.loc[index, self.columnOriginal])).lstrip()[expected_pos:expected_pos+len(token)] == token and
                            text.lstrip()[:len(token)] != token):
                        text = text.replace(token, "")
                        beginning_tokens += token
                        starting_token -= 1
                        expected_pos += len(token)
                        if LOGGER and LOGGER.isEnabledFor(logging.DEBUG):
                            LOGGER.debug(f"Restored order for token {token} : {original} => {beginning_tokens+text}")
                    else:
                        starting_token = -1
                text = beginning_tokens + text
                return text if self._enter_translation(index, text, force, status) else None
            
    def _offensive_entry_status(self, index:Any) -> Any|None:
        try:
            status = self.translate.status.loc[index]
            if status & self.ENTRY_SKIPPED:
                return status | self.ENTRY_MULTIPLE_OFFENDINGS
            elif status & self.ENTRY_SUSPECTED_OFFENDING:
                return status | self.ENTRY_SKIPPED
            else:
                return status | self.ENTRY_SUSPECTED_OFFENDING
        except KeyError:
            return None
            
    def offensive_content(self, index:Any):
        with self._translateLock:
            if index not in self.translate.index:
                if LOGGER:
                    LOGGER.debug(f"Cannot mark potential offensive content #{index}, index corrupted")
                return                
            index_loc:int = self.content.index.get_loc(index) # type: ignore
            for i in range(max(index_loc - self.MARK_PREVIOUS_ITEMS_UPON_BOT_REFUSAL, 0), index_loc + 1):
                i_index = self.content.index[i]
                status = self._offensive_entry_status(i_index)
                if LOGGER:
                    LOGGER.debug(f"Marking potential offensive content #{i_index}, status update {self.translation_status_flags(status)}")
                assert(status is not None)
                self._enter_translation(i_index, self.original(i_index), False, status)
                
    def pending_entries(self) -> pd.DataFrame:
        return self.content.loc[(self.translate.status & (self.ENTRY_TRANSLATED | self.ENTRY_TRANSLATING | self.ENTRY_SKIPPED)) == 0]
                    
    def open_batch(self, user, count_recurrent:bool, batch_size:int|None=None, max_length:int|None=None, repeat:int|None=None) -> Batch|None:
        """
        :raises ExclusiveAccessViolationError: if a new batch cannot be opened because content is in exclusive use by another user
        """
        content = self.content
        if repeat is None:
            repeat = self.default_repeat
        if max_length:
            if hasattr(self, "average_length_per_entry") and self.average_length_per_entry: # type: ignore
                size = max(max_length // self.average_length_per_entry - repeat, repeat + 1) # type: ignore
                if not batch_size or size < batch_size:
                    batch_size = size
                else:
                    if LOGGER:
                        LOGGER.debug(f"max_length={max_length} specified, but batch_size={batch_size} more restrictive than estimated {size}")
            else:
                if LOGGER:
                    LOGGER.debug(f"max_length={max_length} specified, but {type(self).__name__} does not support this estimation")
        if batch_size is None:
            batch_size = self.default_batch_size
        with self._translateLock:
            exclusive_user = self.exclusive_user() if self.exclusive_user else None
            if exclusive_user and exclusive_user != user:
                raise ExclusiveAccessViolationError("Content in exclusive use by " + str(exclusive_user))
            if hasattr(self, "_not_translatable"):
                if LOGGER:
                    LOGGER.info(f"Lazy removing {len(self._not_translatable)} non translatable entries")
                for index in self._not_translatable:
                    self._enter_translation(index, str(content.loc[index, self.columnOriginal]), False, self.translate.status.loc[index] | self.ENTRY_TRANSLATED)
                if len(self._not_translatable) > 0:
                    self.onPersist(None)
                del self._not_translatable
            blank = self.pending_entries()
            if len(blank) == 0:
                return None
            first_loc:int = content.index.get_loc(blank.index[0]) # type: ignore
            repeated = content.iloc[max(first_loc - repeat, 0):first_loc].loc[
                (self.translate.iloc[max(first_loc - repeat, 0):first_loc].loc[:, 'status'] & (self.ENTRY_SKIPPED | self.ENTRY_SUSPECTED_OFFENDING)) == 0
            ]
            new = blank.head(batch_size - len(repeated))
            if LOGGER:
                LOGGER.debug(f"Opening new batch of max {batch_size} entries, char count {new[self.columnOriginal].str.len().sum()} + {repeated[self.columnOriginal].str.len().sum()} ({len(repeated)} repeated), still {len(blank)} remaining entries in total")
                if LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                    LOGGER.log(logging.VERBOSE, self.translate.loc[blank.index].apply(self.translation_status_flags, axis=1)) # type: ignore
                    LOGGER.log(logging.VERBOSE, "Repeating:") # type: ignore
                    LOGGER.log(logging.VERBOSE, repeated[self.columnOriginal]) # type: ignore
            self.translate.loc[new.index, 'status'] |= self.ENTRY_TRANSLATING
            if count_recurrent:
                self.translate.loc[new.index, 'status'] += 1
            self.users += 1 
            return Batch(self, new, repeated)
    
    def completion(self) -> dict:
        return {self.COMPLETION_TOTAL:len(self.content), 
                self.COMPLETION_SKIPPED:len(self.translate.loc[(self.translate.status & (self.ENTRY_SKIPPED | self.ENTRY_TRANSLATED)) == self.ENTRY_SKIPPED]), 
                self.COMPLETION_TRANSLATED:len(self.translate.loc[(self.translate.status & self.ENTRY_TRANSLATED) != 0])}

    def shift_translated(self,
                         indexFirst:int,
                         indexLast:int,
                         shiftDir:Literal["earlier", "later"],
                        ) -> None:
        shiftFirst:int = self.content.index.get_loc(indexFirst) # type: ignore
        shiftLast:int = self.content.index.get_loc(indexLast) # type: ignore
        if shiftDir == "earlier":
            first = shiftFirst - 1
            last = shiftLast
            inc = 1
        else:
            first = shiftLast + 1
            last = shiftFirst
            inc = -1
        for i in range(first, last, inc):
            inew = self.content.index[i]
            if inc == 1:
                iold = self.content.index[i+1]
            else:
                iold = self.content.index[i-1]
            self.content.loc[inew, self.columnTranslated] = self.content.loc[iold, self.columnTranslated]
        self.content.loc[self.content.index[last],self.columnTranslated] = ""
    
    def serialize(self) -> str:
        json = self.content.to_json(orient="split") if self.content is not None else ""
        return json or ""

    def onPersist(self, _:Any) -> None:
        pass

    def onFinalizeTranslation(self):
        pass


class IndexedEntries:
    """
    :raises ConnectionAbortedError: if parsing severely fails (probable hallucination). Should close running conversation and start a new one, potentially skipping the item during translation of which the error happened (ConnectionAbortedError.errno).
    """

    def __init__(self, text:str, skip_last:bool=False):
        self.text = text
        self.skip_last = skip_last
        self._start = self._end = 0
        self._iterations = 0
        self._last_index, self._last_text, self._last_end = self._find_next()

    def __iter__(self):
        return self

    def _find_next(self) -> tuple[Decimal|int|None,str,int]:
        self._iterations += 1
        i = -1
        while i < 0:
            indexStart = self.text.find(Content.INDEX_PREFIX, self._start)
            if indexStart == -1:
                return (None, "", 0)
            i = Content._indexValue(self.text[indexStart + Content.LEN_INDEX_PREFIX :])
            self._start = indexStart + Content.LEN_INDEX_PREFIX
        indexStart = self.text.find(Content.INDEX_SUFFIX, self._start) + Content.LEN_INDEX_SUFFIX
        self._start = indexStart
        iterations = 0
        while True:
            iterations += 1
            if iterations > Content.MAX_INDICES:
                raise ConnectionAbortedError(i, f"Exceeded {Content.MAX_INDICES} internal iterations while searching for IndexedEntries. Malformed input likely.  Current start: {self._start}, text: {self.text[self._start:self._start+50]}")
            next_index = self.text.find(Content.INDEX_PREFIX, self._start)
            if next_index == -1:
                next_index = len(self.text)
            elif self.text[next_index - 1] == ':' or Content._indexValue(self.text[next_index + Content.LEN_INDEX_PREFIX :]) < -1:
                self._start = next_index + Content.LEN_INDEX_PREFIX
                continue
            return (i, 
                    Content._unquote(self.text[indexStart:], end=next_index - indexStart),
                    next_index)
                
    def __next__(self) -> tuple[Decimal|int,str]:
        end = self._last_end
        index, text, self._last_end = self._find_next()
        if self._iterations > Content.MAX_INDICES:
            raise ConnectionAbortedError(index, f"Exceeded {Content.MAX_INDICES} iterations while searching for IndexedEntries.  Malformed input likely: {self.text}")
        if (self.skip_last and index is None) or (self._last_index is None):
            raise StopIteration
        self._end = end
        index, self._last_index = self._last_index, index
        text, self._last_text = self._last_text, text
        return index, text
    
    def remainder(self) -> str:
        return self.text[self._end:]


T = TypeVar("T")
class FileBasedContent (Content, Generic[T], ABC):

    PD_COLUMN_ENGLISH_TEXT = "English"
    PD_COLUMN_GREEK_TEXT = "Greek"

    @abstractmethod
    def read_file(self, file:str|None, original:bool) -> list[T]:
        """ 
        Read content from file and store as original or translation from previous session.
        If file is None, this is the first session and a new template for translation needs to be returned.
        """
        assert not (file is None and original), "A file must exist to be read as original"
    
    @abstractmethod
    def create_dataframe(self, englishContent:list[T], greekContent:list[T]) -> pd.DataFrame:
        pass
    
    @classmethod
    def original_content_suffix(cls, extension:str) -> str:
        return "." + cls.PD_COLUMN_ENGLISH_TEXT[:2].lower() + extension

    def _read_content(self, input_file:str, output_file:str|None, initialize:bool) -> tuple[list[T],list[T]]:
        extpos = input_file.rfind(".")
        if extpos == -1:
            extpos = len(input_file)
            ext = ""
        else:
            ext = "." + input_file[extpos + 1:]
        original_file = input_file[:extpos] + self.original_content_suffix(ext)
        if output_file is None:  # use the old scheme (.en. as original)
            if not os.path.isfile(original_file): 
                # first session, we need to read the specified input file, set up a new output file with same filename,
                # then set up the original file as input (rename it) and use the new name from now on
                if not os.path.isfile(input_file):
                    raise FileNotFoundError(f"Neither {input_file} nor {original_file} exists")
                self.input_file = input_file
                self.output_file = input_file
                englishList = self.read_file(input_file, True)
                greekList = self.read_file(None, False)
                if initialize and not DEBUG_READ_ONLY:
                    shutil.copyfile(input_file, original_file)
                    os.remove(input_file)
                    self.input_file = original_file
            else:
                # continuation session, we use as output file the specified input file (read it if it exists)
                # and as input file the original file
                self.input_file = original_file
                self.output_file = input_file
                englishList = self.read_file(original_file, True)
                if not os.path.isfile(input_file):
                    greekList = self.read_file(None, False)
                else:
                    greekList = self.read_file(input_file, False)
        else: # output_file is used for translation (read it if it exists), input_file is the original
            assert not os.path.isfile(original_file), f"File {original_file} was also found probably indicating a previous \
translation session having overwritten the original file! Retry using the .en. file as input file instead."
            if not os.path.isfile(input_file):
                raise FileNotFoundError(f"Input file {input_file} does not exist")
            self.input_file = input_file
            self.output_file = output_file
            englishList = self.read_file(input_file, True)
            if os.path.isfile(output_file):
                greekList = self.read_file(output_file, False)
            else:
                greekList = self.read_file(None, False)
        return englishList, greekList

    def is_already_translated(self, row:pd.Series) -> bool:
        return row[self.PD_COLUMN_GREEK_TEXT] != "" or (row[self.PD_COLUMN_ENGLISH_TEXT] == "") or (row[self.PD_COLUMN_ENGLISH_TEXT] is None)
    
    def __init__(self, 
                 content:pd.DataFrame|str|tuple[list[T],list[T]],
                 signature:T|None,
                 read_only:bool,
                 restart:bool
                ):
        self.signature = signature
        self.output_file = None
        self.read_only = read_only
        self._initializeLock = threading.Lock()
        self._restart = restart
        if isinstance(content, pd.DataFrame):
            _content = content
            self.input_file = None
            self._content_initialized = True
        else:
            if isinstance(content, str):
                # Defer reading until first access
                _content = None
                self.input_file = content
                self._content_initialized = False
            elif isinstance(content, list) and len(content) == 2 and isinstance(content[0], list) and isinstance(content[1], list):
                englishContent = content[0]
                greekContent = content[1]
                _content = self.create_dataframe(englishContent, greekContent)
                self.input_file = None
                self._content_initialized = True
            elif isinstance(content, list):
                englishContent = content
                greekContent = []
                _content = self.create_dataframe(englishContent, greekContent)
                self.input_file = None
                self._content_initialized = True
            else:
                raise ValueError("Unknown content type " + str(type(content)))    
        if _content is not None:
            if DEBUG_CONTENT_CAP:
                LOGGER.info(f"TESTING mode on, limiting content processing to {DEBUG_CONTENT_CAP} entries") # type: ignore
                _content = _content.loc[DEBUG_CONTENT_CAP_OFFSET:DEBUG_CONTENT_CAP_OFFSET+DEBUG_CONTENT_CAP]
            skip = _content.loc[_content.apply(self.is_already_translated, axis=1)].index if not restart else None
            super().__init__(_content, self.PD_COLUMN_ENGLISH_TEXT, self.PD_COLUMN_GREEK_TEXT, skip=skip)
        else:
            # Don't call super().__init__ until content is loaded
            self._content = None
        if DEBUG_READ_ONLY and LOGGER:
            LOGGER.warning("DEBUG_READ_ONLY is on, not persisting translation results")
    
    def _read(self, input_file:str, output_file:str|None, scope:tuple[int,int]|None) -> bool:
        if self._content_initialized:
            return False
        if LOGGER:
            LOGGER.info("Reading content...")
        englishContent, greekContent = self._read_content(input_file, output_file, not self.read_only)
        if LOGGER:
            LOGGER.debug(f"Read {len(englishContent)} original and {len(greekContent)} translated entries")
        df = self.create_dataframe(englishContent, greekContent)
        if scope is not None:
            start_index = df.index.min() if scope[0] is None or scope[0] == -1 else scope[0]
            end_index = df.index.max() if scope[1] is None or scope[1] == -1 else scope[1]
            df = df.loc[start_index:end_index]
        if DEBUG_CONTENT_CAP:
            if LOGGER:
                LOGGER.info(f"TESTING mode on, limiting content processing to {DEBUG_CONTENT_CAP} entries")
            df = df.loc[DEBUG_CONTENT_CAP_OFFSET:DEBUG_CONTENT_CAP_OFFSET+DEBUG_CONTENT_CAP]
        skip = df.loc[df.apply(self.is_already_translated, axis=1)].index if not self._restart else None
        super().__init__(df, self.PD_COLUMN_ENGLISH_TEXT, self.PD_COLUMN_GREEK_TEXT, skip=skip)
        self._content_initialized = True
        self._content = df
        tlen = df[self.PD_COLUMN_ENGLISH_TEXT].apply(len).sum()
        if (e := len(df)):
            if LOGGER:
                LOGGER.info(f"{type(self).__name__} {self.description()} containing {tlen} characters over {e} entries")
            self.average_length_per_entry = tlen // e
            self.default_batch_size = DEBUG_OVERRIDE_BATCH_SIZE if DEBUG_OVERRIDE_BATCH_SIZE else max(min(self.hint_maximum_translation_length() // self.average_length_per_entry, 35), 1)
            self.default_repeat = DEBUG_OVERRIDE_REPEAT if DEBUG_OVERRIDE_REPEAT else self.default_batch_size // 10
        return True

    def read(self, input_file:str, output_file:str|None=None, scope:tuple[int,int]|None=None) -> bool:
        with self._initializeLock:
            return self._read(input_file, output_file, scope)

    @property
    def content(self) -> pd.DataFrame:
        with self._initializeLock:
            if not self._content_initialized:
                if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS):
                    LOGGER.log(LOGGING_VERBOSE_PLUS, Exception().with_traceback(None), stack_info=True)
                assert self.input_file
                self._read(self.input_file, None, None)
            if self._content is None:
                raise RuntimeError("Content is still None after initialization.")
            return self._content
    
    @content.setter
    def content(self, new:pd.DataFrame):
        with self._initializeLock:
            with self._translateLock:
                self._content = new
                del self.translate
    
    def description(self) -> str:
        if self.input_file is None:
            return super().description()
        if self.output_file:
            return f"{os.path.basename(self.input_file)} -> {os.path.basename(self.output_file)}"
        return self.input_file


class Subtitles (FileBasedContent[srt.Subtitle]):
    
    PD_COLUMN_TIMESTAMP_START = "Timestamp"
    PD_COLUMN_TIMESTAMP_END = "Time End"
    MAX_ATTEMPTS_BEFORE_SKIPPING = 7

    @classmethod
    def srtParse(cls, text:str) -> list[srt.Subtitle]:
        try:
            return list(srt.parse(text))
        except srt.SRTParseError as e:
            error = str(e)
            OFFSET_ERROR = "Expected contiguous start of match or end of input at char 0, but started at char "
            pos = error.find(OFFSET_ERROR)
            if pos == -1:
                raise e
            else:
                posOffset = pos + len(OFFSET_ERROR)
                return cls.srtParse(text[int(error[posOffset:posOffset+1]):])

    def read_file(self, file:str|None, original:bool) -> list[srt.Subtitle]:
        super().read_file(file, original)
        if file:
            f,text = subtitles_utils.openUnknownFile(file, "r", io.TextIOWrapper.read)
            f.close()
            return self.srtParse(text)
        else:
            return []

    def create_dataframe(self, englishContent:list[srt.Subtitle], greekContent:list[srt.Subtitle]) -> pd.DataFrame:
        data = pd.DataFrame({
            self.PD_COLUMN_TIMESTAMP_START: x.start,
            self.PD_COLUMN_ENGLISH_TEXT: x.content,
            self.PD_COLUMN_GREEK_TEXT: "",
            self.PD_COLUMN_TIMESTAMP_END: x.end
        } for x in englishContent)
        for x in greekContent:
            data.loc[data[self.PD_COLUMN_TIMESTAMP_START] == x.start, self.PD_COLUMN_GREEK_TEXT] = x.content
        data.index += 1
        return data

    def __init__(self, 
                 subtitles:pd.DataFrame|str|tuple[list[srt.Subtitle],list[srt.Subtitle]],
                 signature:srt.Subtitle|None=None,
                 read_only:bool=False,
                 restart:bool=False
                ):
        super().__init__(subtitles, signature, read_only, restart)
        self.default_repeat = DEBUG_OVERRIDE_REPEAT if DEBUG_OVERRIDE_REPEAT else 3
        self.default_batch_size = DEBUG_OVERRIDE_BATCH_SIZE if DEBUG_OVERRIDE_BATCH_SIZE else 35

    def onPersist(self, index:Any) -> None:
        super().onPersist(index)
        if not self.output_file:
            return
        greekSubtitles = [srt.Subtitle(None, pd.Timedelta(x[self.PD_COLUMN_TIMESTAMP_START]), pd.Timedelta(x[self.PD_COLUMN_TIMESTAMP_END]), x[self.PD_COLUMN_GREEK_TEXT]) for (_, x) in self.content.iterrows()]
        if not (self.signature is None):
            greekSubtitles.append(self.signature)
        if not DEBUG_READ_ONLY:
            if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                LOGGER.log(logging.VERBOSE, # type: ignore
                           f"Persisting srt: {self.output_file}")
            srtText = srt.compose(greekSubtitles)
            f,_ = subtitles_utils.openUnknownFile(self.output_file, "w", io.TextIOWrapper.write, srtText)
            if f != None:
                f.close()


class HtmlParagraph:
    
    _EQUALITY_METADATA = ("isbn", "chapter", "paragraph")

    @classmethod
    def preview(cls, paras:Iterable["HtmlParagraph"]) -> str:
        preview = []
        for p in paras:
            preview.append(str(p))
        return '\n'.join(preview)

    def __init__(self,
                 *,
                 original:Tag|str|None=None,
                 translation:Tag|None=None,
                 **metadata):
        if isinstance(original, str):
            self.original = BeautifulSoup("<center><p>" + original + "</p></center>", 'html.parser')
        else:
            self.original = original
        self._original_entry = None
        self._translation = translation
        self._translated_entry = None
        self._cached_translation = translation is not None
        if metadata is None:
            metadata = {}
        if "isbn" not in metadata:
            metadata["isbn"] = None
        self.metadata = metadata
        self._done = 0
        self._hash = None
        
    @property
    def original_html(self) -> str:
        return str(self.original) if self.original else ""
        
    @property
    def translated_html(self) -> str:
        return str(self.translation) if self.translation else ""
    
    @staticmethod
    def _compound_entry(tag:Tag|None) -> str:
        if not tag:
            return ""
        subentries = []
        for i, c in enumerate(tag.descendants):
            string = c.string if (isinstance(c, NavigableString) and c.string is not None) else "" # type: ignore
            subentries.append(Content.composeEntry(-2-i, string))
            if LOGGER and LOGGER.isEnabledFor(1):
                LOGGER.log(1, f"_compound_entry #{i}, {c}".encode("utf-8"))
        return "".join(subentries) 

    @property
    def original_entry(self) -> str:
        if self._original_entry is None:
            self._original_entry = self._compound_entry(self.original)
        return self._original_entry
   
    @property
    def translated_entry(self) -> str:
        if self._translated_entry is None:
            if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS):
                LOGGER.log(LOGGING_VERBOSE_PLUS, (f"Translation: " + str(self._translation)).encode("utf-8"))
            self._translated_entry = self._compound_entry(self._translation)
            if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS):
                LOGGER.log(LOGGING_VERBOSE_PLUS, ("Entry: " + self._translated_entry).encode("utf-8"))
        return self._translated_entry
    
    @translated_entry.setter
    def translated_entry(self, value:str):
        assert value is not None, "translated_entry cannot be mutated to None for HtmlParagraph: " + str(self)
        self._translated_entry = value
        self._cached_translation = False
        
    @property
    def translation(self) -> Tag|None:
      try:
        if not self._cached_translation:
            if self.translated_entry is None:
                return None
            i = 0
            assert self.original, "At least one of original or translation should be given when having created HtmlParagraph: " + str(self)
            tag = copy.copy(self.original)
            children = list(tag.descendants)
            while i < len(children):
                try:
                    _, t = Content.parseEntry(self.translated_entry, index=-2-i) if self.translated_entry else (None, "")
                except IndexError:
                    if LOGGER and LOGGER.isEnabledFor(logging.DEBUG):
                        LOGGER.debug(f"Could not find tag #{-2-i} in {self.translated_entry}, falling back to plain text")
                    tag.string = Content.entryText(self.translated_entry)
                    break
                if t:
                    if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS): # type: ignore
                        LOGGER.log(LOGGING_VERBOSE_PLUS, f"translation() setting {-2-i} to {t}, was {type(children[i])} string={children[i].string}") # type: ignore
                    if not isinstance(children[i], NavigableString):
                        if LOGGER and LOGGER.isEnabledFor(logging.DEBUG):
                            LOGGER.debug(f"Expected #{i} NavigableString but found {type(children[i]).__name__} {str(children[i])} for translated_entry={self.translated_entry}, original_entry={self.original_entry}, falling back to plain text")
                        tag.string =  Content.entryText(self.translated_entry)
                        break
                    children[i].replace_with(NavigableString(t))
                elif isinstance(children[i], NavigableString):
                    children[i].replace_with(NavigableString(""))
                i += 1
            self._translation = tag
            self._cached_translation = True
            self._done = i
        return self._translation
      except Exception as e:
        if LOGGER:
            LOGGER.warning(e, exc_info=1) # type: ignore
        else:
            print(str(e).encode("utf-8"))
        return None
    
    @property
    def done(self) -> bool:
        return self.original is None or self._done == len(list(self.original.descendants))

    def text(self, translated:bool=False) -> str:
        if not translated:
            return self.original.get_text().strip() if self.original else ""
        return self.translation.get_text().strip() if self.translation is not None else ""
    
    def _internal_text(self, translated:bool=False) -> str:
        if not translated:
            return self.original.get_text().strip() if self.original else ""
        return self.translation.get_text().strip() if self.translation is not None else ""
    
    def wc(self, translated:bool=False) -> int:
        return len(self.text(translated).split(" "))
    
    def len(self, translated:bool=False) -> int:
        return len(self.text(translated))
    
    def __len__(self) -> int:
        return self.len(translated=False)
    
    def __str__(self) -> str:
        s = "✓ " if self.done else "  "
        t = self.metadata.get("title", "")
        if t:
            t = t + " "
        p = self.metadata.get("paragraph", -1)
        if p > -1:
            t = t + "#" + str(p)
        if t:
            t = "(" + t + ") "
        s = s + t + "[" + self._internal_text() + "]"
        if (t := self._internal_text(translated=True)):
            s = s + " = [" + t + "]"
        return s
    
    def __eq__(self, other):
        if type(self) != type(other):
            return False
        if all(m in self.metadata for m in self._EQUALITY_METADATA) and all(m in other.metadata for m in self._EQUALITY_METADATA):
            return all(self.metadata[m] == other.metadata[m] for m in self._EQUALITY_METADATA)
        return self.original == other.original
    
    def __hash__(self):
        if self._hash is None:
            clazz = 51
            h = 0
            found = False
            for m in self._EQUALITY_METADATA:
                h += clazz * hash(self.metadata.get(m))
                if m in self.metadata:
                    found = True
                clazz = clazz * 51 - 1
            assert found, f"Need at least one metadata out of {str(self._EQUALITY_METADATA)} to hash {str(self)}, found none in {str(self.metadata)}"
            self._hash = h
        return self._hash

    def __getattr__(self, name:str):
        if name in self.metadata:
            return self.metadata[name]
        if not UNDER_DEBUGGING:
            raise AttributeError(f"HtmlParagraph has no attribute '{name}'")
    

B = TypeVar("B")
I = TypeVar("I")
class _HtmlBasedBook (FileBasedContent[HtmlParagraph], Generic[B,I], ABC):
    
    DEBUG_PERSIST_HTML = False
    PD_COLUMN_PARAGRAPH = "Paragraph"

    @abstractmethod
    def read_ebook(self, name:str) -> B:
        pass    

    @abstractmethod
    def isbn(self, book:B) -> str|None:
        pass

    @abstractmethod
    def _chapter_ids(self, book:B) -> list[str|int]:
        pass

    @abstractmethod
    def _get_item_with_id(self, book:B, chapter_id:str|int) -> I|None:
        pass

    @abstractmethod
    def _get_content(self, item:I) -> bytes:
        pass

    @abstractmethod
    def _set_content(self, item:I, content:bytes) -> None:
        pass
    
    @abstractmethod
    def _insert_signature_pos(self) -> tuple[str|None, int|None]:
        pass
    
    def _paragraphs(self, soup:BeautifulSoup) -> list[Tag]:
        return soup.find_all('p')

    def parsed_chapter(self, book:B|None, chapter_id:str|int) -> BeautifulSoup:
        parsed_chapters = self._original_parsed_chapters if book else self._translated_parsed_chapters
        if chapter_id in parsed_chapters:
            soup = parsed_chapters[chapter_id]
        else:
            item = self._get_item_with_id(book or self.translated_book, chapter_id)
            assert item, f"Ebook chapter {chapter_id} not found"
            soup = BeautifulSoup(self._get_content(item), 'html.parser')
            if self.signature:
                signature_text = self.signature.text().strip()
                paragraphs = self._paragraphs(soup)
                for paragraph in paragraphs:
                    if paragraph.text.strip() == signature_text:
                        if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                            LOGGER.log(logging.VERBOSE,  # type: ignore
                                       f"Signature found: {paragraph} at {chapter_id}, removing".encode("utf-8"))
                        paragraph.decompose()
            parsed_chapters[chapter_id] = soup
            if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                LOGGER.log(logging.VERBOSE,  # type: ignore
                           f"Parsed {chapter_id} of {str(book)[:500] or str(self.translated_book)[:500]}, {len(souptext := self._get_content(item))} characters [{souptext[:500]}...]".encode("utf-8"))
        return soup

    def parsed_tags(self, book:B|None, chapter_id:str|int) -> list[Tag]:
        parsed_paragraphs = self._original_parsed_paragraphs if book else self._translated_parsed_paragraphs
        if chapter_id in parsed_paragraphs:
            paragraphs = parsed_paragraphs[chapter_id]
        else:
            parsed_chapter = self.parsed_chapter(book, chapter_id)
            paragraphs = self._paragraphs(parsed_chapter)
            parsed_paragraphs[chapter_id] = paragraphs
            if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                LOGGER.log(logging.VERBOSE,  # type: ignore
                           f"Parsed {len(paragraphs)} paragraphs of {chapter_id}.{str(book)[:500] or str(self.translated_book)[:500]}")
            if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS):
                for t in paragraphs:
                    LOGGER.log(LOGGING_VERBOSE_PLUS, ("  " + str(t)).encode("utf-8"))
        return paragraphs
    
    def create_paragraphs(self, book:B|None, chapter_id:str|int, specify_original:bool) -> list[HtmlParagraph]:
        parsed_chapter = self.parsed_chapter(book, chapter_id)
        isbn = self.isbn(book or self.translated_book)
        title = ' '.join([heading.get_text() for heading in parsed_chapter.find_all('h1')])
        if specify_original:        
            paragraphs = [HtmlParagraph(original=para, isbn=isbn, title=title, chapter=chapter_id, paragraph=p)
                          for (p, para) in enumerate(self.parsed_tags(book, chapter_id))]
        else:
            paragraphs = [HtmlParagraph(translation=para, isbn=isbn, title=title, chapter=chapter_id, paragraph=p)
                          for (p, para) in enumerate(self.parsed_tags(book, chapter_id))]
        if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
            LOGGER.log(logging.VERBOSE,  # type: ignore
                        f"Created {len(paragraphs)} paragraphs for {chapter_id}")
        return paragraphs
    
    def _invalidate_cached_paragraphs(self, chapter_id:str|int):
        if chapter_id in self._translated_parsed_paragraphs:
            del self._translated_parsed_paragraphs[chapter_id]

    def _invalidate_cache(self):
        self._translated_parsed_chapters = {}
        self._translated_parsed_paragraphs = {}
    
    def hint_minimum_translation_length(self) -> int:
        return 30
    
    def update_translated_paragraphs(self, paragraphs:list[HtmlParagraph]):
        if not paragraphs:
            return
        chapter_id = paragraphs[0].chapter
        assert chapter_id is not None
        item = self._get_item_with_id(self.translated_book, chapter_id)
        assert item, f"Ebook chapter {chapter_id} not found"
        parsed_tags = self.parsed_tags(None, chapter_id)
        output = None
        for paragraph in paragraphs:
            assert paragraph.chapter == chapter_id, f"Found paragraph {str(paragraph)} beloning to different chapter than {chapter_id}"
            paragraph_index = paragraph.paragraph
            if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                LOGGER.log(logging.VERBOSE, f"{chapter_id} #{paragraph_index}: {paragraph.original} => {paragraph.translation}") # type: ignore
            assert paragraph.translation
            if paragraph_index is None:
                assert len(paragraphs) == 1, "Cannot append new paragraph as part of a batch"
                if (l := len(parsed_tags)):
                    parsed_tags[l - 1].insert_after(paragraph.translation)
                else:
                    parsed_chapter = self.parsed_chapter(self.translated_book, chapter_id)
                    if parsed_chapter.body:
                        parsed_chapter.body.append(paragraph.translation)
                        if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                            LOGGER.log(logging.VERBOSE, f"{chapter_id}: Introduced first paragraph {paragraph.translation}") # type: ignore
                        output = str(parsed_chapter).encode("utf-8")
                    self._invalidate_cached_paragraphs(chapter_id)
            elif paragraph_index >= 0:
                parsed_tags[paragraph_index].replace_with(paragraph.translation)
                self._invalidate_cached_paragraphs(chapter_id)
            else: # FIXME
                assert len(paragraphs) == 1, "Cannot insert new paragraph as part of a batch"
                parsed_tags[-paragraph_index - 1].insert_before(paragraph.translation)
                self._invalidate_cached_paragraphs(chapter_id)
        if output is None:
            output = str(self.parsed_chapter(None, chapter_id)).encode("utf-8")
        self._set_content(item, output)

    def read_file(self, file:str|None, original:bool) -> list[HtmlParagraph]:
        super().read_file(file, original)
        assert self.input_file
        book = self.read_ebook(file or self.input_file)
        if not original:
            self.translated_book = book
        if file:
            chapters_paragraphs = [chapter_paragraphs
                                   for chapter_id in self._chapter_ids(book)
                                   if len(chapter_paragraphs := self.create_paragraphs(book if original else None, chapter_id, original)) > 0]
            paragraphs = [paragraph for chapter_paragraphs in chapters_paragraphs for paragraph in chapter_paragraphs]
        else:
            for chapter_id in self._chapter_ids(book):
                if len(chapter_paragraphs := self.create_paragraphs(book if original else None, chapter_id, True)) > 0:
                    start = datetime.now()
                    for paragraph in chapter_paragraphs:
                        paragraph.translated_entry = ""
                    self.update_translated_paragraphs(chapter_paragraphs)
                    if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
                        LOGGER.log(logging.VERBOSE,  # type: ignore
                                   f"Initialize translation({chapter_id}) completed in {(datetime.now() - start).total_seconds()} sec")
            paragraphs = []
        self._invalidate_cache()
        return paragraphs

    def create_dataframe(self, englishContent:list[HtmlParagraph], greekContent:list[HtmlParagraph]) -> pd.DataFrame:
        data = pd.DataFrame({
            self.PD_COLUMN_ENGLISH_TEXT: x.original_entry,
            self.PD_COLUMN_GREEK_TEXT: "",
            self.PD_COLUMN_PARAGRAPH: x
        } for x in englishContent)
        #filtered_data = data.loc[data[self.PD_COLUMN_PARAGRAPH].isin(greekContent)] UNSAFE, failing only in VS Code environment
        greek_content_set = set(greekContent)
        filtered_data = data[data[self.PD_COLUMN_PARAGRAPH].apply(lambda x: x in greek_content_set)]
        g = len(greekContent)
        f = len(filtered_data)
        assert g == f, f"Found {f} filtered data for {g} translated entries"
        translations = {x: x.translated_entry for x in greekContent if x.text(translated=True)}
        #data[self.PD_COLUMN_GREEK_TEXT] = data[self.PD_COLUMN_PARAGRAPH].map(translations).fillna(data[self.PD_COLUMN_GREEK_TEXT]) UNSAFE, failing only in VS Code environment
        data[self.PD_COLUMN_GREEK_TEXT] = data[self.PD_COLUMN_PARAGRAPH].apply(translations.get).fillna(data[self.PD_COLUMN_GREEK_TEXT])
        for paragraph in filtered_data[self.PD_COLUMN_PARAGRAPH]:
            translated_entry = translations.get(paragraph, None)
            if translated_entry:
                if LOGGER and LOGGER.isEnabledFor(LOGGING_VERBOSE_PLUS):
                    LOGGER.log(LOGGING_VERBOSE_PLUS, f"Paragraph {str(paragraph)} for {translated_entry}".encode("utf-8"))
                paragraph.translated_entry = translated_entry
        if not len(data):
            data = pd.DataFrame(columns=[self.PD_COLUMN_ENGLISH_TEXT, self.PD_COLUMN_GREEK_TEXT, self.PD_COLUMN_PARAGRAPH])
        if LOGGER and LOGGER.isEnabledFor(logging.VERBOSE): # type: ignore
            LOGGER.log(logging.VERBOSE, data[self.PD_COLUMN_GREEK_TEXT]) # type: ignore
        return data
        
    def is_not_translatable(self, row:pd.Series) -> bool:
        return (not row[self.PD_COLUMN_PARAGRAPH].text()) and (not self.is_already_translated(row)) # type: ignore

    def _read(self, input_file:str, output_file:str|None, scope:tuple[int,int]|None) -> bool:
        initialized = super()._read(input_file, output_file, scope)
        if not initialized:
            return False
        if self.signature is not None:
            item, pos = self._insert_signature_pos()
            if item is not None:
                self.signature.metadata["chapter"] = item
                self.signature.metadata["paragraph"] = pos
                self.signature.translated_entry = self.signature.original_entry
                self.update_translated_paragraphs([self.signature])
                if LOGGER:
                    LOGGER.debug(f"Inserted signature at {item}.{pos}")
        return True

    def __init__(self, 
                 ebook:pd.DataFrame|str|tuple[list[HtmlParagraph],list[HtmlParagraph]],
                 signature:HtmlParagraph|None=None,
                 read_only:bool=False,
                 restart:bool=False
                ):
        self._original_parsed_chapters = {}
        self._translated_parsed_chapters = {}
        self._original_parsed_paragraphs = {}
        self._translated_parsed_paragraphs = {}
        super().__init__(ebook, signature, read_only, restart)

    def _enter_translation(self, index:Any, text:str, force:bool, status:int) -> bool:
        if super()._enter_translation(index, text, force, status):
            row = self.content.loc[index]
            paragraph = row[self.PD_COLUMN_PARAGRAPH]
            paragraph.translated_entry = row[self.PD_COLUMN_GREEK_TEXT]
            self.update_translated_paragraphs([paragraph])
            return True
        else:
            return False
        
    def offensive_content(self, index:Any):
        super().offensive_content(index)
        self._invalidate_cache()

    def onFinalizeTranslation(self):
        super().onFinalizeTranslation()
        if self.DEBUG_PERSIST_HTML:
            full_html = ""
            for chapter_id, soup in self._original_parsed_chapters.items():
                full_html += f"<h1>{chapter_id}</h1>"
                full_html += str(soup)
            with tempfile.NamedTemporaryFile(delete=False, suffix=".html") as debugfile:
                debugfile.write(full_html.encode("utf-8"))
                if LOGGER:
                    LOGGER.info("Original HTML content saved to %s", debugfile.name) 


class HtmlPage(_HtmlBasedBook[BeautifulSoup, BeautifulSoup]):
    
    MINIMUM_PERSIST_TIME = 10
    
    def __init__(self,
                 html_file: pd.DataFrame | str | tuple[list[HtmlParagraph], list[HtmlParagraph]],
                 signature: HtmlParagraph | None = None,
                 read_only: bool = False,
                 restart: bool = False
                ):
        super().__init__(html_file, signature, read_only, restart)
        self._chapters = None
        self.rate_limiter = RateLimiter(self.MINIMUM_PERSIST_TIME)

    def read_ebook(self, file):
        try:
            with open(file, 'r', encoding='utf-8') as f:
                book = BeautifulSoup(f, 'html.parser')
                return book
        except UnicodeDecodeError:
            try:
                with open(file, 'r', encoding='latin-1') as f:
                    book = BeautifulSoup(f, 'html.parser')
                    return book
            except Exception as e:
                if LOGGER:
                    LOGGER.error(f"Error reading ebook with latin-1 encoding: {e}")
                raise
        except Exception as e:
            if LOGGER:
                LOGGER.error(f"Error reading ebook with utf-8 encoding: {e}")
            raise

    def isbn(self, book: BeautifulSoup) -> str | None:
        meta_tag = book.find('meta', attrs={'scheme': 'ISBN'})
        if meta_tag:
            return meta_tag['content'] # type: ignore
        return None
    
    @staticmethod
    def _body(soup:BeautifulSoup) -> Tag:
        body = soup.find("body")
        assert body and isinstance(body, Tag), "Body tag not found in: " + str(soup)[:500]
        return body
    
    def _chapter_ids(self, book: BeautifulSoup) -> list[int]:
        return [0]
    
    def _get_item_with_id(self, book: BeautifulSoup, chapter_id: int) -> BeautifulSoup | None:
        return book

    def _get_content(self, item: BeautifulSoup) -> bytes:
        return self._body(item).encode("utf-8")

    def _set_content(self, item:BeautifulSoup, content:bytes) -> None:
        self._body(item).replace_with(self._body(BeautifulSoup(content, "html.parser")))

    def _insert_signature_pos(self) -> tuple[int, int|None]:
        return 0, None

    def onPersist(self, index:Any) -> None:
        super().onPersist(index)
        if not self.output_file:
            return
        if not self.rate_limiter.allowed():
            return
        if not DEBUG_READ_ONLY:
            if LOGGER:
                LOGGER.debug(f"Persisting HTML: {self.output_file}")
            with open(self.output_file, "w", encoding="utf-8") as f:
                f.write(str(self.translated_book))

    def onFinalizeTranslation(self):
        super().onFinalizeTranslation()
        if not DEBUG_READ_ONLY:
            self.rate_limiter.reset()
            self.onPersist(None)


class Ebook (_HtmlBasedBook[epub.EpubBook,epub.EpubItem]):

    MINIMUM_PERSIST_TIME = 10
    
    class LaxEpubReader (epub.EpubReader):
        class InternalFileError(epub.EpubException):
            def __init__(self, code, message, filename):
                super().__init__(code, message)
                self.filename = filename
            def __repr__(self):
                return "<InternalFileError: %s -> %s>"  % (self.filename, self.msg)
            def __len__(self) -> int:
                return 0
        def read_file(self, name):
            name = epub.zip_path.normpath(name)
            try:
                return self.zf.read(name) # type: ignore
            except (AttributeError, KeyError) as e:
                return self.InternalFileError(-1, str(e), name)

    def read_ebook(self, name:str) -> epub.EpubBook:
        reader = self.LaxEpubReader(name)
        book = reader.load()
        reader.process()
        return book
    
    def isbn(self, book:epub.EpubBook) -> str|None:
        idents = book.get_metadata('DC', 'identifier')
        for ident in idents:
            for kind in ident[1].values():
                if kind == "ISBN":
                    return ident[0]
        return None
    
    def _chapter_ids(self, book:epub.EpubBook) -> list[str|int]:
        return [x.get_id() for x in book.get_items_of_type(ITEM_DOCUMENT)]

    def _get_item_with_id(self, book:epub.EpubBook, chapter_id:str|int) -> epub.EpubItem|None:
        item = book.get_item_with_id(chapter_id)
        if isinstance(item, epub.EpubHtml):
            item.get_content = _patched_EbookItem_get_content.__get__(item, epub.EpubHtml)
        return item

    def _get_content(self, item:epub.EpubItem) -> bytes:
        return item.content

    def _set_content(self, item:epub.EpubItem, content:bytes) -> None:
        item.set_content(content)
        
    def _insert_signature_pos(self) -> tuple[str|None, int|None]:
        items = list(self.translated_book.get_items())
        first = 0
        while first < len(items) and (not isinstance(items[first], epub.EpubHtml)):
            first += 1
        if first >= len(items):
            return None, None
        return items[first].get_id() or "", None

    def __init__(self,
                 ebook:pd.DataFrame|str|tuple[list[HtmlParagraph],list[HtmlParagraph]],
                 signature:HtmlParagraph|None=None,
                 read_only:bool=False,
                 restart:bool=False
                ):
        if isinstance(ebook, str) and ebook.lower().endswith('.mobi'):
            epub_path = os.path.splitext(ebook)[0] + '.epub'
            if not os.path.exists(epub_path):
                if LOGGER:
                    LOGGER.info(f"Converting MOBI to EPUB: {ebook} -> {epub_path}")
                mobi_to_epub(ebook, epub_path)
            else:
                if LOGGER:
                    LOGGER.info(f"Found existing EPUB for MOBI: {epub_path}")
            ebook = epub_path
        super().__init__(ebook, signature, read_only, restart)
        self.rate_limiter = RateLimiter(self.MINIMUM_PERSIST_TIME)

    def onPersist(self, index:Any) -> None:
        super().onPersist(index)
        if not self.output_file:
            return
        if not self.rate_limiter.allowed():
            return
        if not DEBUG_READ_ONLY:
            if LOGGER:
                LOGGER.debug(f"Persisting EPUB: {self.output_file}")
            epub.write_epub(self.output_file, self.translated_book)

    def onFinalizeTranslation(self):
        super().onFinalizeTranslation()
        if not DEBUG_READ_ONLY:
            self.rate_limiter.reset()
            self.onPersist(None)
            

def mobi_to_epub(mobi_path: str, epub_path: str):
    """
    Convert a .mobi file to .epub using Calibre's ebook-convert CLI tool.
    Raises RuntimeError if conversion fails or Calibre is not installed.
    """
    from shutil import which
    if which('ebook-convert') is None:
        raise RuntimeError("Calibre's ebook-convert tool is required for MOBI to EPUB conversion. Please install Calibre and ensure 'ebook-convert' is in your PATH.")
    result = subprocess.run(['ebook-convert', mobi_path, epub_path], capture_output=True)
    if result.returncode != 0:
        raise RuntimeError(f"Conversion failed: {result.stderr.decode(errors='ignore')}")


def test_Ebook(filename, summarize=0, **kwargs):
    ebook = Ebook(filename, read_only=True, **kwargs)
    for paragraph in ebook.content[Ebook.PD_COLUMN_PARAGRAPH].head(summarize):
        print(str(paragraph).encode("utf-8"))
    return ebook


if __name__== '__main__':
    initLogger(debug_console=True)
    assert LOGGER
    LOGGER.addHandler(logging.handlers.WatchedFileHandler(r"../server/test/translation_content_ebook.log", mode="w", encoding='utf8'))
    LOGGER.setLevel(5)
    DEBUG_READ_ONLY = True
    start = datetime.now()
    ebook = test_Ebook(
        r"../server/test/document_0.pdf"
        , summarize=100)
    LOGGER.info(f"Completed in {(datetime.now() - start).total_seconds()} sec")