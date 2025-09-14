from server.api import *
import logging

FLASK_HOST                          :str                    = "0.0.0.0"
FLASK_PORT                          :int                    = 19999
SOURCE_LANGUAGE                     :str                    = "English"
TARGET_LANGUAGE                     :str                    = "Greek"
LOGGING_LEVEL                       :int                    = logging.DEBUG

TELEGRAM_BOT_NAME                   :str                    = "TranslatePiBot"
TELEGRAM_BOT_DEFAULT_USER_ID        :int|None               = None
TELEGRAM_BOT_TOKEN                  :str|None               = None

# Translators to configure upon start

SERVICES                            :list[dict]             = [
                                                               {FIELD_ID: "gpt4free", FIELD_CLASS: "Gpt4FreeTranslator"}
                                                              ]

# Translator-specific configuration
"""
GeminiTranslator_api_key            :list[str]              = ["YOUR_API_KEY"]
Gpt4FreeTranslator_proxies          :list[str|None]|None    = None
"""

# Translator default parameters overriding
"""
Translator_retry_time                                       = 10.0
"""
