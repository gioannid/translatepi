import sys
import logging
import logging.handlers
# project dependencies
sys.path.append('../../src')
import server.mutable_queue
import translation_content
sys.path.append('../../server')
import translate_pi_server_config # type: ignore

DEBUG_CONSOLE = False
DEBUG_SKIP_NOTIFICATIONS = False
APP_NAME = "TranslatePi v3"
LOG_NAME = "translatepi_server"
SCRIPT_LOG_FILE_PATH = "../../server/scripts.log/"
SCRIPT_LOG_FILE_INFO = "_%Y%m%d-%H%M%S.log"
TESTING = False

LOGGER = None
LOG_HANDLER = None
logging.VERBOSE = 5 # type: ignore
logging.addLevelName(logging.VERBOSE, "VERBOSE") # type: ignore

def isDebug():
    return translation_content.DEBUG_CONTENT_CAP or translation_content.DEBUG_SIMULATE_TRANSLATION or translation_content.DEBUG_READ_ONLY

def initLogger(level, console_log, path:str="../../server/"):
    global LOGGER
    global LOG_HANDLER
    if LOGGER is not None:
        LOGGER.warning(f"Logger already configured with level {LOGGER.level} and handler {type(LOG_HANDLER).__name__}, ignoring call to initLogger({level}, {console_log})")
        return
    LOGGER = logging.getLogger(LOG_NAME)
    if console_log:
        LOG_HANDLER = logging.StreamHandler()
    else:
        LOG_HANDLER = logging.handlers.WatchedFileHandler(path + LOG_NAME + ".log", mode="w", encoding='utf8')
    LOG_HANDLER.setFormatter(logging.Formatter('%(asctime)s|%(name)s|%(levelname)s|%(message)s'))
    LOGGER.addHandler(LOG_HANDLER)
    LOGGER.propagate = False
    LOGGER.setLevel(level)
    translatorLogger = logging.getLogger(translation_content.LOG_NAME)
    translatorLogger.addHandler(LOG_HANDLER)
    translatorLogger.propagate = False
    translatorLogger.setLevel(level)
    translation_content.initLogger(logger=translatorLogger, debug_console=DEBUG_CONSOLE) # type: ignore
    
def translator_config(translator:str|None, param:str):
    value = None
    found = False
    try:
        value = getattr(translate_pi_server_config, "Translator_" + param)
        found = True
    except AttributeError:
        pass
    if translator:
        try:
            value = getattr(translate_pi_server_config, translator + "_" + param)
            found = True
        except AttributeError:
            pass
    if found and LOGGER:
        LOGGER.info(f"Default configuration for {translator or 'Translator'}.{param} = {value}")
    return value


jobs = server.mutable_queue.MutableQueue()
jobsDone = server.mutable_queue.MutableQueue()
