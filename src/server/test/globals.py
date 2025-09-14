from typing import Any
import unittest
import sys
import pprint
from json import JSONDecodeError
import pandas as pd
import os
import shutil
# project dependencies
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..\\..\\..'))
print(f"Project folder detected by {__file__}: {project_root}")
sys.path.insert(0, os.path.join(project_root, 'src'))
sys.path.insert(0, os.path.join(project_root, 'server'))
import translators
import translation_content
import server.api as api

class TestTranslatePi(unittest.TestCase):
    
    SERVICE_TEST = "test_service"
    
    JOB_COMPLETION_TIMEOUT_SECONDS = 70
    
    JOB_CONTENT = pd.DataFrame([
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again " + api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again " + api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again " + api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again " + api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""}
            ], index=list(range(0, 6))).to_json(orient="split")
    JOB_CONTENT_LONG = pd.DataFrame([
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again " + api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again " + api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again " + api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again " + api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again " + api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again " + api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again again" + api.TestJob.date(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""},
                {api.TestJob.PD_COLUMN_ENGLISH_TEXT: "and again again again" + api.TestJob.time(), api.TestJob.PD_COLUMN_GREEK_TEXT: ""}
            ], index=list(range(0, 10))).to_json(orient="split")
    SERVICE_NAME_1 = "test_service_1"
    SERVICE_NAME_2 = "test_service_2"

    def init_services(self):
        db = self.get(api.Endpoint.ROOT.url())
        for service in db[api.FIELD_SERVICES]: # type: ignore
            self.delete(api.Endpoint.SERVICES.url(service=service[api.FIELD_ID]))
        
    def noTelegramBot(self):
        import translate_pi_server_config # type: ignore
        translate_pi_server_config.TELEGRAM_BOT_TOKEN = None

    def setUpApp(self, 
                 logging_level,
                 file_logging=None,
                 simulate_translation=False,
                 simulated_translation_delay=0.3,
                 batch_size=None,
                 read_only=True
                 ):
        import server.globals
        server.globals.TESTING = True
        server.globals.DEBUG_CONSOLE = False
        server.globals.initLogger(logging_level, console_log=file_logging is None, path=file_logging if file_logging else "")
        if batch_size:
            translation_content.DEBUG_OVERRIDE_BATCH_SIZE = batch_size
        translation_content.DEBUG_OVERRIDE_REPEAT = 1
        translation_content.DEBUG_READ_ONLY = read_only
        translation_content.DEBUG_SIMULATE_TRANSLATION = simulate_translation
        translators.UppercaseTranslator.DEBUG_SIMULATED_TRANSLATION_DELAY = simulated_translation_delay
        import server.translate_server
        self.client = server.translate_server.app.test_client()
        self.client.testing = True # type: ignore
        self.logger = server.globals.LOGGER
        self.log(f"** Using simulated_translation={simulate_translation}, logging_level={logging_level} and file_logging={file_logging} **")

    def log(self, text):
        if hasattr(self, "logger"):
            self.logger.info(text)
        else:
            print(text)

    def print(self, response, print_if_changed=None, skip_print=False):
        try:
            data = response.json
        except JSONDecodeError:
            data = None
        output = "(same as above)" if print_if_changed and data == print_if_changed else data
        self.log(f"{response.request.method} {response.request.url}: {response.status_code} {output if isinstance(output, str) else (response.text if output is None else '')}")
        if not skip_print and (type(output) is dict or type(output) is list):
            self.log(pprint.pformat(output))
        self.log("\n")
        return data
    
    def postput(self, verb, endpoint, json, success):
        post = verb(endpoint, json=json)
        self.print(post)
        if success:
            self.assertLessEqual(post.status_code, 299)
        else:
            self.assertGreater(post.status_code, 299)
        return post
    
    def post(self, endpoint, json, success=True):
        return self.postput(self.client.post, endpoint, json, success)
    
    def put(self, endpoint, json, success=True):
        return self.postput(self.client.put, endpoint, json, success)

    def delete(self, endpoint, status:Any=202):
        delete = self.client.delete(endpoint)
        self.print(delete)
        if status:
            self.assertEqual(delete.status_code, status)
        return delete

    def get(self, endpoint, status:Any=200, print_if_changed=None, skip_print=False) -> list|dict:
        get = self.client.get(endpoint)
        json = self.print(get, print_if_changed=print_if_changed, skip_print=skip_print)
        if status:
            self.assertEqual(get.status_code, status)
        jsontext = str(json)
        #self.assertFalse("'None'" in jsontext)
        #self.assertFalse('"None"' in jsontext)
        return json # type: ignore

    def verifyEndpointLists(self, endpoints, greaterEqual=None, lessEqual=None, print_if_changed=None):
        jsons = []
        for i, endpoint in enumerate(endpoints):
            json = self.get(endpoint, print_if_changed=(print_if_changed[i] if print_if_changed else None))
            if greaterEqual is not None:
                self.assertGreaterEqual(len(json), greaterEqual)
            if lessEqual is not None:
                self.assertLessEqual(len(json), lessEqual)
            jsons += [json]
        return jsons
    
    def cookies(self, webservice):
        return translators.getCookiesFromBrowser(webservice)

    def new_file(self, runner, content, name, suffix, **kwargs):
        if translation_content.DEBUG_READ_ONLY:
            runner(content, name + "_0" + suffix, **kwargs)
        else:
            if os.path.isfile(name + translation_content.FileBasedContent.original_content_suffix(suffix)):
                self.log(f"Removing {name + suffix} and substituting with {name + translation_content.FileBasedContent.original_content_suffix(suffix)}")
                os.remove(name + suffix)
                os.rename(name + translation_content.FileBasedContent.original_content_suffix(suffix), name + suffix)
            runner(content, name + suffix, **kwargs)
    
    def restore_file(self, name, suffix):
        if os.path.isfile(name + "_orig" + suffix):
            self.log(f"Found {name}_orig{suffix}, restoring as {name}{suffix}")
            if os.path.isfile(name + suffix):
                self.log(f"Storing existing {name}{suffix} as {name}_1{suffix}")
                if os.path.isfile(name + "_1" + suffix):
                    os.remove(name + "_1" + suffix)
                os.rename(name + suffix, name + "_1" + suffix)
            os.rename(name + "_orig" + suffix, name + suffix)
            
    def continue_file(self, runner, content, name, suffix, **kwargs):
        if translation_content.DEBUG_READ_ONLY:
            runner(content, name + suffix, **kwargs)
        else:
            self.restore_file(name, suffix)
            shutil.copy(name + suffix, name + "_orig" + suffix)
            runner(content, name + suffix, **kwargs)
            self.restore_file(name, suffix)
        
