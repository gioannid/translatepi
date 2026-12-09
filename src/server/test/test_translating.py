import time
import sys
import os
import logging
# project dependencies
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..\\..\\..'))
print(f"Project folder detected by {__file__}: {project_root}")
sys.path.insert(0, os.path.join(project_root, 'src'))
sys.path.insert(0, os.path.join(project_root, 'server'))
import server.test.globals
import server.api as api
import translation_content
from translation_content import Content
import translators
import server.globals as globals

OPENAI_BATCH_SERVICE = {
            api.FIELD_ID: "openai_test",
            api.FIELD_CLASS: "OpenAIBatchTranslator",
            api.FIELD_STATUS: api.STATUS_RUNNING,
            translators.OpenAITranslator.FIELD_MODEL: "gpt-4o-mini",
            api.FIELD_TEST: False
        }

SUBTITLES_JOB = {
            api.FIELD_ID: "../../server/test/subtitles_short.srt",
            api.FIELD_CLASS: str(api.JobClass.SUBTITLES),
            api.FIELD_MAX_SERVICES: 1,
            api.FIELD_RETAIN_CONTENT: True
        }


class Test_1_Workflows (server.test.globals.TestTranslatePi):
    
    LOGGING_LEVEL = logging.DEBUG
    
    def setUp(self):
        self.noTelegramBot()
        super().setUp()
        self.setUpApp(self.LOGGING_LEVEL, 
                      simulate_translation=True, 
                      simulated_translation_delay=0.01, 
                      file_logging="../../server/test/test_translating_workflows_"
#                    , read_only=False
                      )
        self.init_services()
        json1 = {api.FIELD_ID:self.SERVICE_TEST,
                 api.FIELD_TEST:False}
        self.post(api.Endpoint.SERVICES.url(), json1)

    def test_01a_subtitles(self): 
        self.log("**** test_01_subtitles ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        json = {api.FIELD_ID:"../../server/test/subtitles.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * (2 if self.LOGGING_LEVEL < 10 else 1)):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs) 
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(self.content)
        
    def test_01b_subtitles_gap(self): 
        self.log("**** test_01b_subtitles_gap ****")
        translation_content.DEBUG_CONTENT_CAP = 350
        json = {api.FIELD_ID:"../../server/test/subtitles_gap.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs) 
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(self.content)

    def run_ebook(self, content, file:str, cap:int, max_length:int):
        translation_content.DEBUG_CONTENT_CAP = cap
        json1 = {api.FIELD_ID:self.SERVICE_TEST,
                 translators.Translator.FIELD_MAX_LENGTH: max_length,
                 api.FIELD_TEST:False}
        self.post(api.Endpoint.SERVICES.url(), json1)
        json = {api.FIELD_ID:file, 
                api.FIELD_CLASS:str(content),
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * (2 if self.LOGGING_LEVEL < 10 else 1)):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=content), print_if_changed=jobs) 
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(self.content)
        for i, d in enumerate(self.content["data"]): # type: ignore
            o = Content.convert_to_curly_quotes(d[2]["original_html"].lower())
            t = Content.convert_to_curly_quotes(d[2]["translated_html"].lower())
            self.assertEqual(o, t, "Corrupted content found at entry #" + str(i))
       
    def test_02_epub_new(self):
        self.log("**** test_02_epub_new ****")
        self.new_file(self.run_ebook, api.JobClass.EBOOK, "../../server/test/ebook_simulated", ".epub", cap=150, max_length=100)
            
    def test_03_epub_continuation(self):
        self.log("**** test_03_epub_continuation ****")
        self.continue_file(self.run_ebook, api.JobClass.EBOOK, "../../server/test/ebook_simulated", ".epub", cap=300, max_length=100)

    def test_04_html_new(self): 
        self.log("**** test_04_html_new ****")
        self.new_file(self.run_ebook, api.JobClass.HTML, "../../server/test/page", ".html", cap=150, max_length=100)

    def test_05_html_continuation(self): 
        self.log("**** test_05_html_continuation ****")
        self.continue_file(self.run_ebook, api.JobClass.HTML, "../../server/test/page", ".html", cap=300, max_length=100)


    def test_2_multiple_services(self):
        self.log("**** test_2_multiple_services ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        json = {api.FIELD_ID:"../../server/test/subtitles.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_RETAIN_CONTENT:False}
        self.post(api.Endpoint.ROOT.url(), json)
        time.sleep(5)
        json[api.FIELD_ID] = "../../server/test/subtitles2.srt"
        json[api.FIELD_RETAIN_CONTENT] = True
        self.post(api.Endpoint.ROOT.url(), json)
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 2) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * 2):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs)
        self.assertEqual(len(jobs), 2)
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNone(content)
        content = self.get(api.Endpoint.CONTENT.url(jobclass=json[api.FIELD_CLASS], job=json[api.FIELD_ID]))
        self.assertFalse(any(jobs[1][api.FIELD_WARNING]))
        self.assertEqual(jobs[1][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[1][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[1][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(content)

    def test_3_multiple_services_common_job(self):
        self.log("**** test_3_multiple_services_common_job ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        json = {api.FIELD_ID:"../../server/test/subtitles.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_MAX_SERVICES:3,
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs) 
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(content)
        if hasattr(self, "content"):
            self.assertEqual(content, self.content)
        
    def test_4_common_job_rainy_case(self):
        self.log("**** test_4_common_job_rainy_case ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})

        json = {api.FIELD_ID:"../../server/test/subtitles.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_MAX_SERVICES:3,
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        time.sleep(3)
        running = self.get(api.Endpoint.RUNNING.url(jobclass=json[api.FIELD_CLASS], job=json[api.FIELD_ID]))
        self.assertTrue(all(running[api.FIELD_LATEST_INDEX].values())) # type: ignore
        self.assertEqual(len(running[api.FIELD_LATEST_INDEX].values()), 3) # type: ignore

        self.delete(api.Endpoint.SERVICES.url(service=self.SERVICE_TEST))
        time.sleep(1)
        services = self.get(api.Endpoint.SERVICES.url())
        self.assertEqual(len(services), 2)
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * 2):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs)
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertTrue(all(jobs[0][api.FIELD_LATEST_INDEX].values())) # type: ignore
        self.assertEqual(len(jobs[0][api.FIELD_LATEST_INDEX].values()), 3) # type: ignore
        self.assertIsNotNone(content)
        if hasattr(self, "content"):
            self.assertEqual(content, self.content)

    def test_5_common_job_many_services(self):
        self.log("**** test_5_common_job_many_services ****")
        translation_content.DEBUG_CONTENT_CAP = 800
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_TEST + "B",
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2 + "B",
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        job = "../../server/test/subtitles.srt"
        json = {api.FIELD_ID:job, 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_MAX_SERVICES:3,
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        
        jobs = []
        running = {}
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * 2):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs) 
            if len(jobs) == 0:
                running = self.get(api.Endpoint.RUNNING.url(jobclass=api.JobClass.SUBTITLES, job=job), status=None, print_if_changed=running)
                if running:
                    self.assertLessEqual(len(running[api.FIELD_RUNNING]), 3) # type: ignore
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(content)
        if hasattr(self, "content"):
            self.assertEqual(content, self.content)

    def test_6_subtitles_openai(self):
        self.log("**** test_6_subtitles_openai ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.delete(api.Endpoint.SERVICES.url(service=self.SERVICE_TEST))
        time.sleep(1)
        translation_content.DEBUG_SIMULATE_TRANSLATION = False
        translators.OpenAITranslator.DEBUG_SIMULATE = True
        translation_content.DEBUG_READ_ONLY = True
        service = dict(OPENAI_BATCH_SERVICE)
        service[api.FIELD_CLASS] = "OpenAITranslator"
        self.post(api.Endpoint.SERVICES.url(), service)
        self.post(api.Endpoint.ROOT.url(), SUBTITLES_JOB)
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and
               (services[0][api.FIELD_STATUS] == api.STATUS_RUNNING) and
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs)
        self.assertEqual(services[0][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertEqual(
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] +
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED],
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL]
        )
        self.assertIsNotNone(self.content)

    def _require_openai_key(self):
        api_keys = (
            OPENAI_BATCH_SERVICE.get(translators.OpenAITranslator.FIELD_API_KEY)
            or translators.DEFAULT_CONFIGURATION_OPTIONS[translators.OpenAIBatchTranslator.__name__][translators.OpenAITranslator.FIELD_API_KEY]
        )
        if not any(api_keys or []):
            self.skipTest("No OpenAI API key defined")
        
    def test_7a_subtitles_openai_batch(self):
        self._require_openai_key()
        self.log("**** test_7_subtitles_openai_batch ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.delete(api.Endpoint.SERVICES.url(service=self.SERVICE_TEST))
        time.sleep(1)
        translation_content.DEBUG_SIMULATE_TRANSLATION = False
        translation_content.DEBUG_OVERRIDE_BATCH_SIZE = 5
        translators.OpenAITranslator.DEBUG_SIMULATE = True
        translators.OpenAIBatchTranslator.DEBUG_RETAIN_ARTIFACTS = True
        translation_content.DEBUG_READ_ONLY = True
        self.post(api.Endpoint.SERVICES.url(), OPENAI_BATCH_SERVICE)
        self.post(api.Endpoint.ROOT.url(), SUBTITLES_JOB)
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and
               (services[0][api.FIELD_STATUS] == api.STATUS_RUNNING) and
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs)
        self.assertEqual(services[0][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertEqual(
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] +
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED],
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL]
        )
        self.assertIsNotNone(self.content)

    def test_7b_epub_openai_batch(self):
        self._require_openai_key()
        self.log("**** test_7b_epub_openai_batch ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.EBOOK), status=None)
        self.delete(api.Endpoint.SERVICES.url(service=self.SERVICE_TEST))
        time.sleep(1)
        translation_content.DEBUG_SIMULATE_TRANSLATION = False
        translators.OpenAITranslator.DEBUG_SIMULATE = True
        translation_content.DEBUG_READ_ONLY = True
        self.post(api.Endpoint.SERVICES.url(), OPENAI_BATCH_SERVICE)
        json = {api.FIELD_ID:"../../server/test/ebook_simulated.epub", 
                api.FIELD_CLASS:str(api.JobClass.EBOOK),
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and
               (services[0][api.FIELD_STATUS] == api.STATUS_RUNNING) and
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * 2):
            time.sleep(1)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.EBOOK), print_if_changed=jobs)
        self.assertEqual(services[0][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertEqual(
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] +
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED],
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL]
        )
        self.assertIsNotNone(self.content)

    def test_8_content_exclusive_use(self):
        self.log("**** test_8_content_exclusive_use ****")
        translation_content.DEBUG_CONTENT_CAP = 200
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), status=None)
        self.delete(api.Endpoint.SERVICES.url(service=self.SERVICE_TEST))
        time.sleep(1)
        translation_content.DEBUG_SIMULATE_TRANSLATION = False
        translation_content.DEBUG_OVERRIDE_BATCH_SIZE = 5
        translators.OpenAITranslator.DEBUG_SIMULATE = True
        translation_content.DEBUG_READ_ONLY = True
        json1 = {api.FIELD_ID:self.SERVICE_TEST,
                 api.FIELD_CLASS:translators.UppercaseTranslator.__name__,
                 api.FIELD_TEST:False}
        self.post(api.Endpoint.SERVICES.url(), json1)
        job = dict(SUBTITLES_JOB)
        job[api.FIELD_ID] = "../../server/test/subtitles.srt"
        job[api.FIELD_MAX_SERVICES] = 3
        self.post(api.Endpoint.ROOT.url(), job)
        time.sleep(1)
        self.post(api.Endpoint.SERVICES.url(), OPENAI_BATCH_SERVICE)
         
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs) 
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertNotEqual(services[1][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertIsNotNone(content)
        if hasattr(self, "content"):
            self.assertEqual(content, self.content)


class Test_2_Jobs (server.test.globals.TestTranslatePi):
    
    def setUp(self):
        self.noTelegramBot()
        super().setUp()
        self.setUpApp(logging.DEBUG, simulate_translation=True, file_logging="../../server/test/test_translating_jobs_")
        self.init_services()

    def test_1_default_test_jobs(self):
        self.log("**** test_1_default_test_jobs ****")
        globals.TESTING = False
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:True})
        time.sleep(1)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:True})
        time.sleep(1)
        jobs = []
        services = self.get(api.Endpoint.SERVICES.url())
        start = time.time()
        while ((len(jobs) < 2) and
               (services[0][api.FIELD_STATUS] != api.STATUS_NOT_STARTED) and 
               (services[1][api.FIELD_STATUS] != api.STATUS_NOT_STARTED) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), print_if_changed=jobs)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
        self.assertNotEqual(services[0][api.FIELD_STATUS], api.STATUS_NOT_STARTED)
        self.assertNotEqual(services[1][api.FIELD_STATUS], api.STATUS_NOT_STARTED)
        self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
        self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        self.assertFalse(any(jobs[1][api.FIELD_WARNING]))
        self.assertEqual(jobs[1][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED], jobs[1][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertIsNotNone(content)

    def test_2_parallel_jobs(self):
        self.log("**** test_2_parallel_jobs ****")
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_NOT_STARTED,
                                                api.FIELD_TEST:False})
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), status=None)
        for i in ("1", "2"):
            json = {api.FIELD_ID:"UnitTest/Job/" + i, 
                    api.FIELD_CLASS:str(api.JobClass.UNITTEST),
                    api.FIELD_RETAIN_CONTENT:True,
                    api.FIELD_CONTENT:self.JOB_CONTENT}
            self.post(api.Endpoint.ROOT.url(), json)
        time.sleep(2)
        self.verifyEndpointLists([api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_1),
                                  api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_2)])
        
        jobs = []
        start = time.time()
        while ((len(jobs) < 2) and 
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), print_if_changed=jobs)

        content = self.verifyEndpointLists([api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]),
                                            api.Endpoint.CONTENT.url(jobclass=jobs[1][api.FIELD_CLASS], job=jobs[1][api.FIELD_ID])])
        self.assertIsNotNone(content[0])
        self.assertIsNotNone(content[1])
      
    def test_3_interrupt_job(self):
        self.log("**** test_3_interrupt_job ****")
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False,
                                                api.FIELD_COOKIES:None})
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), status=None)
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), status=None)
        json = {api.FIELD_ID:"UnitTest/Job/", 
                api.FIELD_CLASS:str(api.JobClass.UNITTEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)
        job = None
        start = time.time()
        while ((not job or 
               (job[api.FIELD_CLASS] == str(api.JobClass.IDLE))) and # type: ignore
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            job = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_1), print_if_changed=job)

        self.assertEqual(job[api.FIELD_CLASS], str(api.JobClass.UNITTEST)) # type: ignore
        self.delete(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_1))
        
        jobs = []
        service = self.get(api.Endpoint.SERVICES.url(service=self.SERVICE_NAME_1))
        start = time.time()
        while ((len(jobs) == 0) and
               (service[api.FIELD_STATUS] != api.STATUS_NOT_STARTED) and # type: ignore
               (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), print_if_changed=jobs)
            service = self.get(api.Endpoint.SERVICES.url(service=self.SERVICE_NAME_1), print_if_changed=service)
        self.assertIn("Requested translation interrupt", jobs[0][api.FIELD_WARNING][self.SERVICE_NAME_1])
        self.assertEqual(service[api.FIELD_STATUS], "Running") # type: ignore


class Test_3_Translators (server.test.globals.TestTranslatePi):
    
    def setUp(self):
        self.noTelegramBot()
        super().setUp()
        self.setUpApp(logging.DEBUG, 
                      simulate_translation=False, 
                      file_logging="../../server/test/test_translating_translators_"
#                    , read_only=False
                     )
        self.init_services()

    def run_epub(self, _, file:str, cap:int, clazz:str, timeout:int, multiple:bool, 
                 proxies=None, cookies=None, providers:list|None=None, models:list|None=None, max_retries:list|None=None, max_length:int|None=None, rainy_day=False):
        self.log(f"**** {file} using {'multiple ' if multiple else ''}{clazz} {providers if providers else ''}{models if models else ''}****")
        translation_content.DEBUG_CONTENT_CAP = cap
        self.init_services()
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_TEST,
                                                api.FIELD_CLASS:clazz,
                                                api.FIELD_PROXIES:proxies,
                                                translators.Gpt4FreeTranslator.FIELD_PROVIDERS: providers,
                                                translators.Gpt4FreeTranslator.FIELD_MODELS: models,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                translators.Translator.FIELD_RETRY_TIME: 5,
                                                api.FIELD_COOKIES:cookies,
                                                translators.OpenAITranslator.FIELD_ENDPOINT:"http://nas.local",
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_CLASS:clazz,
                                                api.FIELD_PROXIES:proxies,
                                                translators.Gpt4FreeTranslator.FIELD_PROVIDERS: providers,
                                                translators.Gpt4FreeTranslator.FIELD_MODELS: models,
                                                translators.Translator.FIELD_RETRY_TIME: 5,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                translators.Translator.FIELD_RETRY_TIME: 5,
                                                api.FIELD_COOKIES:cookies,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_CLASS:clazz,
                                                api.FIELD_PROXIES:proxies,
                                                translators.Gpt4FreeTranslator.FIELD_PROVIDERS: providers,
                                                translators.Gpt4FreeTranslator.FIELD_MODELS: models,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                translators.Translator.FIELD_RETRY_TIME: 5,
                                                api.FIELD_COOKIES:cookies,
                                                api.FIELD_TEST:False})
        if max_retries is not None:
            self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_TEST, translators.Translator.FIELD_MAX_RETRIES_PER_MIN: max_retries[0], api.FIELD_TEST:False})
            self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1, translators.Translator.FIELD_MAX_RETRIES_PER_MIN: max_retries[1], api.FIELD_TEST:False})
            self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2, translators.Translator.FIELD_MAX_RETRIES_PER_MIN: max_retries[2], api.FIELD_TEST:False})
        if max_length is not None:
            self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_TEST, translators.Translator.FIELD_MAX_LENGTH: max_length, api.FIELD_TEST:False})
            self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1, translators.Gpt4FreeTranslator.FIELD_MAX_LENGTH: max_length, api.FIELD_TEST:False})
            self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2, translators.Gpt4FreeTranslator.FIELD_MAX_LENGTH: max_length, api.FIELD_TEST:False})
        json = {api.FIELD_ID:file, 
                api.FIELD_CLASS:str(api.JobClass.EBOOK),
                api.FIELD_MAX_SERVICES:3 if multiple else 1,
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and 
               [True for x in services if x[api.FIELD_STATUS] == api.STATUS_RUNNING] and
               (time.time() - start) < timeout):
            time.sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.EBOOK), print_if_changed=jobs) 
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
        self.assertNotEqual([x[api.FIELD_STATUS] for x in services], [api.STATUS_NOT_STARTED, api.STATUS_NOT_STARTED, api.STATUS_NOT_STARTED])
        if len(jobs) > 0:
            self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
            if not rainy_day:
                self.assertEqual(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] + jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED], jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL])
            self.assertIsNotNone(self.content)
        else:
            jobs = self.get(api.Endpoint.RUNNING.url())
            self.assertGreater(jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED], 0)

    def run_subtitles(self, clazz:str, job:dict|None=None, timeout:int|None=None, endpoint:str|None=None):
        if not job:
            job = SUBTITLES_JOB
        if not timeout:
            timeout = self.JOB_COMPLETION_TIMEOUT_SECONDS
        self.log(f"**** {job} using {clazz} ****")
        translation_content.DEBUG_READ_ONLY = True
        self.init_services()
        service = {
            api.FIELD_ID: f"{clazz}_test",
            api.FIELD_CLASS: clazz,
            api.FIELD_STATUS: api.STATUS_RUNNING,
            translators.Translator.FIELD_RETRY_TIME: 5,
            api.FIELD_TEST: False
        }
        if endpoint:
            service[translators.OpenAITranslator.FIELD_ENDPOINT] = endpoint
        self.post(api.Endpoint.SERVICES.url(), service)
        self.post(api.Endpoint.ROOT.url(), job)
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        start = time.time()
        while ((len(jobs) < 1) and
               (services[0][api.FIELD_STATUS] == api.STATUS_RUNNING) and
               (time.time() - start) < timeout):
            time.sleep(1)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs)
        self.assertEqual(services[0][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertEqual(
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] +
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED],
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL]
        )
        self.assertIsNotNone(self.content)

    def test_01_epub_new_Gpt4Free(self):
        self.new_file(self.run_epub, api.JobClass.EBOOK, "../../server/test/ebook", ".epub", cap=100, clazz="Gpt4FreeTranslator", 
                      providers=[None], models=[None],
                      timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS * 2, multiple=True)

    def test_02_epub_new_Gpt4Free_providers(self):
        self.new_file(self.run_epub, api.JobClass.EBOOK, "../../server/test/ebook", ".epub", cap=150, clazz="Gpt4FreeTranslator", 
                      providers=['DuckDuckGo', 'DeepInfraChat'], models=[None, 'gemma-3-27b'],
                      timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS * 2, multiple=False
#                      ,cookies=translators.parseCookies("DUMMY=YES")
                      )

    def test_03_epub_new_Google_rainy_day(self):
        self.new_file(self.run_epub, api.JobClass.EBOOK, "../../server/test/ebook", ".epub", cap=100, clazz="GoogleTranslator", proxies=[], timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS * 2, multiple=True, max_retries=[120, 120, 0], rainy_day=True)

    def test_04_epub_new_Google(self):
        self.new_file(self.run_epub, api.JobClass.EBOOK, "../../server/test/ebook", ".epub", cap=150, clazz="GoogleTranslator", proxies=[], timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS, multiple=True)

    def test_05_epub_continuation_Google(self):
        self.continue_file(self.run_epub, api.JobClass.EBOOK, "../../server/test/ebook", ".epub", cap=200, clazz="GoogleTranslator", proxies=[], timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS, multiple=True)

    def test_06_subtitles_openai(self):
        self.run_subtitles("OpenAITranslator")

    def test_07_epub_new_openai(self):
        self.new_file(self.run_epub, api.JobClass.EBOOK, "../../server/test/ebook", ".epub", cap=150, clazz="OpenAITranslator", proxies=[], timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS * 3, multiple=False)

    def test_08_subtitles_openai_batch(self):
        self.log("**** test_08a_subtitles_openai_batch ****")
        translation_content.DEBUG_READ_ONLY = True
        translation_content.DEBUG_OVERRIDE_BATCH_SIZE = 5
        translators.OpenAIBatchTranslator.DEBUG_RETAIN_ARTIFACTS = True
        self.post(api.Endpoint.SERVICES.url(), OPENAI_BATCH_SERVICE)
        self.post(api.Endpoint.ROOT.url(), SUBTITLES_JOB)
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = []
        while ((len(jobs) < 1) and
               (services[0][api.FIELD_STATUS] == api.STATUS_RUNNING)):
            time.sleep(1)
            services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES), print_if_changed=jobs)
        self.assertEqual(services[0][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertEqual(
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TRANSLATED] +
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_SKIPPED],
            jobs[0][api.FIELD_COMPLETION][Content.COMPLETION_TOTAL]
        )
        self.assertIsNotNone(self.content)

    def test_09_subtitles_Gemini(self):
        self.run_subtitles("GeminiTranslator")

    def test_09b_subtitles_Translategemma(self):
        self.run_subtitles("TranslategemmaTranslator", endpoint="http://localhost:10000/")

    def test_10_offensive_language(self): # WARNING: Offensive/NSFW/graphic language used in this test. Refrain from reviewing input file used and test logs if you are minor.
        json = {api.FIELD_ID:"../../server/test/subtitles_offensive_language_short.srt",
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_RETAIN_CONTENT:True}
        self.run_subtitles("Gpt4FreeTranslator", job=json)

    def test_11_long_offensive_language(self): # WARNING: Offensive/NSFW/graphic language used in this test. Refrain from reviewing input file used and test logs if you are minor.
        json = {api.FIELD_ID:"../../server/test/subtitles_offensive_language.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_RETAIN_CONTENT:True}
        self.run_subtitles("Gpt4FreeTranslator", job=json, timeout=self.JOB_COMPLETION_TIMEOUT_SECONDS * 2)

        
class Test_4_Streaming (server.test.globals.TestTranslatePi):
    
    def setUp(self):
        self.noTelegramBot()
        super().setUp()
        self.setUpApp(globals.logging.VERBOSE, file_logging="../../server/test/test_translating_streaming_") # type: ignore
        self.init_services()
 
    def test_1_script_content_debug_GET(self):

        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_NOT_STARTED,
                                                api.FIELD_TEST:False})
        json = {api.FIELD_ID:"UnitTest/Job", 
                api.FIELD_CLASS:str(api.JobClass.UNITTEST),
                api.FIELD_RETAIN_CONTENT:False,
                api.FIELD_CONTENT:self.JOB_CONTENT}

        for endpoint in [api.Endpoint.SCRIPT, api.Endpoint.CONTENT, api.Endpoint.DEBUG]:
            self.log(f"**** test_1_script_content_debug_GET({str(endpoint)}) ****")
            self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), status=None)
            if endpoint == api.Endpoint.DEBUG:
                translators.DEBUG_STREAM_CAP = 5
            self.post(api.Endpoint.ROOT.url(), json)
            time.sleep(1)
            self.get(endpoint.url(service=self.SERVICE_NAME_1 if endpoint != api.Endpoint.DEBUG else None))
            jobs = []
            services = self.get(api.Endpoint.SERVICES.url())
            start = time.time()
            while ((len(jobs) < 1) and
                (services[0][api.FIELD_STATUS] == api.STATUS_RUNNING) and
                (time.time() - start) < self.JOB_COMPLETION_TIMEOUT_SECONDS * 2):
                time.sleep(1)
                services = self.get(api.Endpoint.SERVICES.url(), print_if_changed=services)
                jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), print_if_changed=jobs)
            if endpoint != api.Endpoint.DEBUG:
                self.assertFalse(any(jobs[0][api.FIELD_WARNING]))
                self.assertEqual(jobs[0][api.FIELD_LATEST_INDEX][self.SERVICE_NAME_1], 5)
                