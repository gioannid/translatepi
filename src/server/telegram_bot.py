import sys
import threading
# project dependencies
sys.path.append('../../src')
sys.path.append('../../server')
import server.globals as serv
import translate_pi_server_config # type: ignore
# requirements
import telebot

class TelegramBot:
    def __init__(self, reply_callback):
        if not translate_pi_server_config.TELEGRAM_BOT_TOKEN:
            raise NotImplementedError("No TELEGRAM_BOT_TOKEN defined")
        self.name = translate_pi_server_config.TELEGRAM_BOT_NAME
        self.bot = telebot.TeleBot(translate_pi_server_config.TELEGRAM_BOT_TOKEN)
        self.reply_callback = reply_callback
        self.running = False
        self.lastError = None
        self._default_user_id = translate_pi_server_config.TELEGRAM_BOT_DEFAULT_USER_ID
        self._user_id = None
        self._start = self.bot.message_handler(commands=['start'])(self._start)
        self._stop = self.bot.message_handler(commands=['stop'])(self._stop)
        self._reply = self.bot.message_handler()(self._reply)
        
    @property
    def user_id(self):
        if self._user_id:
            return self._user_id
        return self._default_user_id


    def _start(self, message):
        if self._user_id is None:
            self._user_id = message.chat.id
            self.bot.reply_to(message, f"Hello user #{self._user_id}! You are now connected to {self.name}.")
            serv.LOGGER.info(f"User {self._user_id} connected to {self.name}")
        else:
            self.bot.reply_to(message, "Sorry, only one user is allowed. Already connected user should /stop this bot first.")
        
    def _stop(self, message):
        if self._user_id == message.chat.id:
            self._user_id = None
            self.bot.reply_to(message, f"You have been disconnected from {self.name}. Another user can now connect.")
        else:
            self.bot.reply_to(message, "You are not connected to this bot.")

    def _reply(self, message):
        reply = message.text
        quote = message.reply_to_message.text if message.reply_to_message else ""
        serv.LOGGER.debug(f'Reply received from {self.name} to "{quote}": "{reply}", chat.id={message.chat.id}')
        if self.user_id and message.chat.id == self.user_id:
            if self.reply_callback:
                self.reply_callback(reply, quote)
        else:
            self.bot.reply_to(message, "Sorry, you are not properly connected to this bot. Please /stop if necessary and /start first.")

    def notify(self, text:str, parse_mode:str|None="MarkdownV2") -> str|None:
        if self.user_id:
            try:
                self.bot.send_message(chat_id=self.user_id, text=text, parse_mode=parse_mode)
                return None
            except Exception as e:
                return str(e)
        else:
            return "No user connected"
        
    def _run(self):
        self.running = True
        try:
            self.bot.polling()
            serv.LOGGER.warning(self.name + " exited")
        except Exception as e:
            self.lastError = e
            serv.LOGGER.exception(e)
        self.running = False
            
    def run(self):
        if not self.running:
            self.lastError = None
            threading.Thread(target=self._run, daemon=True).start()
            serv.LOGGER.info(self.name + " (re-)started")
