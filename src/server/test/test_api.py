from time import sleep
import random
import sys
import logging
import time
import os
# project dependencies
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..\\..\\..'))
print(f"Project folder detected by {__file__}: {project_root}")
sys.path.insert(0, os.path.join(project_root, 'src'))
sys.path.insert(0, os.path.join(project_root, 'server'))
import server.test.globals
import server.api as api

class TestApi (server.test.globals.TestTranslatePi):

    def setUp(self):
        self.noTelegramBot()
        super().setUp()
        self.init_services()
        

class Test_0_Services (TestApi):
    
    def setUp(self):
        self.setUpApp(logging.DEBUG, simulate_translation=True, simulated_translation_delay=1)
        super().setUp()
    
    def test_01_services_POST_GET(self):
        json1 = {api.FIELD_ID:self.SERVICE_NAME_1,
                 api.FIELD_STATUS:api.STATUS_NOT_STARTED,
                 api.FIELD_TEST:False,
                 api.FIELD_PASSWORD:"password",
                 api.FIELD_COOKIES:[]}
        self.post(api.Endpoint.SERVICES.url(), json1)
        json2 = {api.FIELD_ID:self.SERVICE_NAME_2,
#                api.FIELD_STATUS:api.STATUS_NOT_STARTED,
                 api.FIELD_TEST:False,
                 api.FIELD_COOKIES:[{"name":"cookie1", "value":"value1"}]}
        self.post(api.Endpoint.SERVICES.url(), json2)
        
        json1[api.FIELD_STATUS] = api.STATUS_RUNNING
        json1[api.FIELD_COOKIES] = [{"name":"cookie2", "value":"value2"}]
        self.post(api.Endpoint.SERVICES.url(), json1)
        json2[api.FIELD_STATUS] = api.STATUS_NOT_STARTED
        del json2[api.FIELD_COOKIES]
        self.post(api.Endpoint.SERVICES.url(), json2)
        
        sleep(2)
        json = self.get(api.Endpoint.SERVICES.url())
        self.assertEqual(len(json), 2)
        self.assertEqual(json[0][api.FIELD_ID], self.SERVICE_NAME_1)
        self.assertEqual(json[0][api.FIELD_STATUS], api.STATUS_RUNNING)
        self.assertEqual(json[0][api.FIELD_COOKIES_COUNT], 1)
        #self.assertEqual(json[0][api.FIELD_PASSWORD], "*" * len("password"))
        self.assertEqual(json[1][api.FIELD_ID], self.SERVICE_NAME_2)
        self.assertEqual(json[1][api.FIELD_STATUS], api.STATUS_NOT_STARTED)
        self.assertEqual(json[1][api.FIELD_COOKIES_COUNT], 1)
        
    def test_02_services_POST_job_running(self):
        json1 = {api.FIELD_ID:self.SERVICE_NAME_1,
                 api.FIELD_STATUS:api.STATUS_RUNNING,
                 api.FIELD_TEST:False}
        self.post(api.Endpoint.SERVICES.url(), json1)

        json = {api.FIELD_ID:"//test/job", 
                api.FIELD_CLASS:str(api.JobClass.UNITTEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(1.1)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1, api.FIELD_STATUS:api.STATUS_NOT_STARTED})
        sleep(0.1)
        service = self.get(api.Endpoint.SERVICES.url(service=self.SERVICE_NAME_1))
        self.assertEqual(service[api.FIELD_STATUS], api.STATUS_TERMINATING) # type: ignore

        sleep(6)
        service = self.get(api.Endpoint.SERVICES.url(service=self.SERVICE_NAME_1))
        self.assertEqual(service[api.FIELD_STATUS], api.STATUS_NOT_STARTED) # type: ignore
        jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST))
        # Below check tests whether service is stopped only after the job is currently handling is completed (not the current behavior)
        #self.assertEqual(jobs[0][api.FIELD_LATEST_INDEX][self.SERVICE_NAME_1], 5)

    def test_03_services_service_GET_DELETE(self):
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), 200)
        json1 = {api.FIELD_ID:self.SERVICE_NAME_1,
                 api.FIELD_STATUS:api.STATUS_RUNNING,
                 api.FIELD_TEST:False}
        self.post(api.Endpoint.SERVICES.url(), json1)
        json = {api.FIELD_ID:r"\\test\job\2", 
                api.FIELD_CLASS:str(api.JobClass.UNITTEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(1.1)

        self.delete(api.Endpoint.SERVICES.url(service=self.SERVICE_NAME_1))

        sleep(2)
        self.get(api.Endpoint.SERVICES.url(service=self.SERVICE_NAME_1), 404)
        jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST))
        self.assertIsNotNone(jobs[0][api.FIELD_WARNING])

    def test_09_root_GET(self):
        import server.globals
        server.globals.TESTING = False
        json2 = {api.FIELD_ID:self.SERVICE_NAME_2,
                 api.FIELD_STATUS:api.STATUS_RUNNING,
                 api.FIELD_TEST:True,
                }
        self.post(api.Endpoint.SERVICES.url(), json2)
        sleep(0.5)

        json = self.get(api.Endpoint.ROOT.url())
        self.assertEqual(len(json[api.FIELD_SERVICES]), 1) # type: ignore
        self.assertIsNotNone(json[api.FIELD_SERVICES][0][api.FIELD_RUNNING]) # type: ignore


class Test_1_Jobs (TestApi):
    
    JOB_NAMES = [
        (r"/complex/path/with/many/directories/including spaces/very long filename (2022) Season 2 S02 (2160p ATVP WEB-DL x265 HEVC 10bit DDP 5.1)/Long.Filename.S02E03.2160p.10bit.ATVP.WEB-DL.DDP5.1.HEVC.srt"
         if i < 5
         else r"\\test/job \&id")
        + str(i) 
        for i in range(0, 10)]

    def setUp(self):
        self.setUpApp(logging.DEBUG, simulate_translation=True, simulated_translation_delay=0.3, batch_size=6)
        super().setUp()
    
    def test_10_running_DELETE_service_on_hold(self):
        json1 = {api.FIELD_ID:self.SERVICE_TEST,
                 api.FIELD_TEST:False}
        self.post(api.Endpoint.SERVICES.url(), json1)
        
        name = r"//test\job"
        json = {api.FIELD_ID:name, 
                api.FIELD_CLASS:str(api.JobClass.UNITTEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(1.1)
        services = self.get(api.Endpoint.SERVICES.url())
        job = self.get(api.Endpoint.RUNNING.url(service=services[0][api.FIELD_ID]))
        self.assertEqual(len(job[api.FIELD_ID]), len(name)) # type: ignore
        json2 = {api.FIELD_ID:services[0][api.FIELD_ID],
                 api.FIELD_STATUS:api.STATUS_NOT_STARTED}
        self.post(api.Endpoint.SERVICES.url(), json2)
        self.get(api.Endpoint.ROOT.url())
        sleep(0.5)
        # Below check tests whether there is still service running because the job is currently handling is not completed yet (not the current behavior)
        #self.delete(api.Endpoint.RUNNING.url(service=services[0][api.FIELD_ID]))
        self.delete(api.Endpoint.RUNNING.url(service=services[0][api.FIELD_ID]), status=404)
        json2[api.FIELD_STATUS] = api.STATUS_RUNNING
        self.post(api.Endpoint.SERVICES.url(), json2)
        sleep(2)

        job = self.get(api.Endpoint.RUNNING.url(service=services[0][api.FIELD_ID]))
        self.assertEqual(job[api.FIELD_CLASS], str(api.JobClass.IDLE)) # type: ignore
        job = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST))
        self.assertNotEqual(job[0][api.FIELD_WARNING], "None")
        services = self.get(api.Endpoint.SERVICES.url())
        self.assertEqual(services[0][api.FIELD_STATUS], api.STATUS_RUNNING)

    def test_11_root_POST_pending_jobclass_GET(self):
        for expectedSuccess in (True, False):
            for i, name in enumerate(self.JOB_NAMES):
                json = {api.FIELD_ID:name, 
                        api.FIELD_CLASS:str(api.JobClass.TEST) if i % 2 == 0 else str(api.JobClass.UNITTEST),
                        api.FIELD_RETAIN_CONTENT:True,
                        api.FIELD_CONTENT:self.JOB_CONTENT}
                self.post(api.Endpoint.ROOT.url(), json, success=expectedSuccess)

        job = self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST, job=self.JOB_NAMES[2]))
        self.assertEqual(job[api.FIELD_ID], self.JOB_NAMES[2]) # type: ignore
        job = self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST, job=self.JOB_NAMES[9]))
        self.assertEqual(job[api.FIELD_ID], self.JOB_NAMES[9]) # type: ignore
        json2 = {api.FIELD_ID:self.SERVICE_TEST,
                 api.FIELD_STATUS:api.STATUS_RUNNING}
        self.post(api.Endpoint.SERVICES.url(), json2)
        json2 = {api.FIELD_ID:self.SERVICE_NAME_2,
                 api.FIELD_STATUS:api.STATUS_RUNNING}
        self.post(api.Endpoint.SERVICES.url(), json2)
        sleep(1)

        self.verifyEndpointLists([api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST),
                                  api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST)],
                                 greaterEqual=3, lessEqual=4)
        
    def test_13_running_GET_DELETE(self):
        services = self.get(api.Endpoint.SERVICES.url())
        for service in services:
            self.assertEqual(service[api.FIELD_STATUS], api.STATUS_TERMINATING)
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), status=None)
        json2 = {api.FIELD_ID:self.SERVICE_TEST,
                 api.FIELD_STATUS:api.STATUS_NOT_STARTED}
        self.post(api.Endpoint.SERVICES.url(), json2)
        json2 = {api.FIELD_ID:self.SERVICE_NAME_2,
                 api.FIELD_STATUS:api.STATUS_NOT_STARTED}
        self.post(api.Endpoint.SERVICES.url(), json2)
        sleep(0.5)
        job1 = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_TEST))[api.FIELD_ID] # type: ignore
        self.assertEqual(job1, "")
        job2 = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_2))[api.FIELD_ID] # type: ignore
        self.assertEqual(job2, "")
        """self.verifyEndpointLists([api.Endpoint.DONE.url(jobclass=api.JobClass.TEST),
                                  api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST)],
                                 greaterEqual=0, lessEqual=0)"""
        json2 = {api.FIELD_ID:self.SERVICE_TEST,
                 api.FIELD_STATUS:api.STATUS_RUNNING}
        self.post(api.Endpoint.SERVICES.url(), json2)
        json2 = {api.FIELD_ID:self.SERVICE_NAME_2,
                 api.FIELD_STATUS:api.STATUS_RUNNING}
        self.post(api.Endpoint.SERVICES.url(), json2)
        sleep(1)
        
        self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST))
        self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST))
        services = self.get(api.Endpoint.SERVICES.url())
        for service in services:
            self.assertEqual(service[api.FIELD_STATUS], api.STATUS_VERIFYING if service[api.FIELD_RUNNING][api.FIELD_CLASS] == str(api.JobClass.TEST) else api.STATUS_RUNNING)
        job1 = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_TEST))[api.FIELD_ID] # type: ignore
        self.assertNotEqual(job1, "")
        job2 = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_2))[api.FIELD_ID] # type: ignore
        self.assertNotEqual(job2, "")
        self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_1), 404)
        
        self.delete(api.Endpoint.RUNNING.url(service=self.SERVICE_TEST))
        self.delete(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_2))
        sleep(1)

        newjob1 = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_TEST))[api.FIELD_ID] # type: ignore
        self.assertNotEqual(newjob1, job1)
        newjob2 = self.get(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_2))[api.FIELD_ID] # type: ignore
        self.assertNotEqual(newjob2, job2)

    def test_14_content_jobclass_job_GET(self):
        jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST))
        while (len(jobs) == 0):
            sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST))
        content = self.get(api.Endpoint.CONTENT.url(jobclass=jobs[0][api.FIELD_CLASS], job=jobs[0][api.FIELD_ID]))
        self.assertIsNotNone(content)

    def test_15_done_GET_DELETE(self):
        self.verifyEndpointLists([api.Endpoint.DONE.url(jobclass=api.JobClass.TEST),
                                  api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST)],
                                 greaterEqual=1)
        
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), 200)
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST), 200)
        self.verifyEndpointLists([api.Endpoint.DONE.url(jobclass=api.JobClass.TEST),
                                  api.Endpoint.DONE.url(jobclass=api.JobClass.UNITTEST)],
                                 greaterEqual=0, lessEqual=0)

    def test_17_pending_jobclass_job_GET_DELETE_PUT(self):
        jsons = self.verifyEndpointLists([api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST),
                                          api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST)],
                                         greaterEqual=1)
        
        random1 = random.randrange(0, len(jsons[0]))
        random2 = random.randrange(0, len(jsons[1]))
        manage1 = jsons[0][random1][api.FIELD_ID]
        manage2 = jsons[1][random2][api.FIELD_ID]
        self.put(api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST, job=manage1), jsons[0][0])
        self.put(api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST, job=manage2), {api.FIELD_ID:""})
        newJsons = self.verifyEndpointLists([api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST),
                                             api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST)],
                                            greaterEqual=1)
        self.assertEqual(jsons[0][random1], newJsons[0][0])
        self.assertEqual(jsons[1][random2], newJsons[1][len(jsons[1]) - 1])
        self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST, job=manage1))
        self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST, job=manage2))
        self.delete(api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST, job=manage1), 200)
        self.delete(api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST, job=manage2), 200)

        self.verifyEndpointLists([api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST)],
                                 greaterEqual=len(jsons[0])-1, lessEqual=len(jsons[0])-1)
        self.verifyEndpointLists([api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST)],
                                 greaterEqual=len(jsons[1])-1, lessEqual=len(jsons[1])-1)
        
    def test_2_getAllJobs(self):
        db = self.get(api.Endpoint.ROOT.url())
        for job in db[api.FIELD_PENDING]: # type: ignore
            self.delete(api.Endpoint.PENDING.url(jobclass=job[api.FIELD_CLASS], job=job[api.FIELD_ID]), status=200)
        for service in db[api.FIELD_SERVICES]: # type: ignore
            self.delete(api.Endpoint.SERVICES.url(service=service[api.FIELD_ID]))

    def test_3_configure_common_job(self):
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), status=None)
        tests:list = self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST)) # type: ignore
        units:list = self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.UNITTEST)) # type: ignore
        for test in tests + units:
            self.delete(api.Endpoint.PENDING.url(jobclass=test[api.FIELD_CLASS], job=test[api.FIELD_ID]), status=200)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_TEST,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_1,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_NAME_2,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:"dummy",
                                                api.FIELD_STATUS:api.STATUS_NOT_STARTED,
                                                api.FIELD_TEST:False})
        sleep(2)
        json = {api.FIELD_ID:"../../server/test/subtitles_short.srt", 
                api.FIELD_CLASS:str(api.JobClass.SUBTITLES),
                api.FIELD_MAX_SERVICES:3,
                api.FIELD_RETAIN_CONTENT:True}
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(2.5)
        
        job = self.get(api.Endpoint.RUNNING.url(jobclass=api.JobClass.SUBTITLES, job=json[api.FIELD_ID]))
        self.assertEqual(len(job[api.FIELD_RUNNING]), 3) # type: ignore
        self.delete(api.Endpoint.PENDING.url(jobclass=api.JobClass.SUBTITLES, job=json[api.FIELD_ID]), status=404)
        self.delete(api.Endpoint.RUNNING.url(service=self.SERVICE_NAME_1))
        sleep(1)
        job = self.get(api.Endpoint.RUNNING.url(jobclass=api.JobClass.SUBTITLES, job=json[api.FIELD_ID]))
        self.assertEqual(len(job[api.FIELD_RUNNING]), 2) # type: ignore
        sleep(10)
        services = self.get(api.Endpoint.SERVICES.url())
        jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0][api.FIELD_MAX_SERVICES], 2)
        self.assertTrue(all(jobs[0][api.FIELD_LATEST_INDEX].values()))
        self.assertEqual(len(jobs[0][api.FIELD_LATEST_CONTENT].values()), 3)
        self.assertEqual(len([x for x in services if x[api.FIELD_STATUS] == api.STATUS_RUNNING]), 3)
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(2)
        self.delete(api.Endpoint.RUNNING.url(jobclass=api.JobClass.SUBTITLES, job=json[api.FIELD_ID]))
        sleep(1)
        self.delete(api.Endpoint.RUNNING.url(jobclass=api.JobClass.SUBTITLES, job=json[api.FIELD_ID]), status=404)
        self.get(api.Endpoint.RUNNING.url(jobclass=api.JobClass.SUBTITLES, job=json[api.FIELD_ID]), status=404)
        sleep(1)        

        jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.SUBTITLES))
        self.assertEqual(len(jobs), 2)
 
    def test_4_specify_translator_class(self):
        self.delete(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST), status=None)
        self.post(api.Endpoint.SERVICES.url(), {api.FIELD_ID:self.SERVICE_TEST,
                                                api.FIELD_STATUS:api.STATUS_RUNNING,
                                                api.FIELD_TEST:False})
        sleep(2)
        json = {api.FIELD_ID:"//test/unacceptable", 
                api.FIELD_CLASS:str(api.JobClass.TEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_SERVICES:["OpenAITranslator"],
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(1)
        json = {api.FIELD_ID:"//test/acceptable1", 
                api.FIELD_CLASS:str(api.JobClass.TEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_SERVICES:["UppercaseTranslator"],
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)
        sleep(0.1)
        json = {api.FIELD_ID:"//test/acceptable2", 
                api.FIELD_CLASS:str(api.JobClass.TEST),
                api.FIELD_RETAIN_CONTENT:True,
                api.FIELD_SERVICES:["UppercaseTranslator"],
                api.FIELD_CONTENT:self.JOB_CONTENT}
        self.post(api.Endpoint.ROOT.url(), json)

        jobs = []
        start = time.time()
        while ((len(jobs) == 0) and
               (time.time() - start) < 10):
            sleep(1)
            jobs = self.get(api.Endpoint.DONE.url(jobclass=api.JobClass.TEST))
        self.assertEqual(jobs[0][api.FIELD_ID], "//test/acceptable1")
        sleep(3)
        jobs = self.get(api.Endpoint.PENDING.url(jobclass=api.JobClass.TEST))
        self.assertEqual(jobs[0][api.FIELD_ID], "//test/unacceptable")


class Test_2_Notifications (server.test.globals.TestTranslatePi):
    
    def reply_handler(self, reply, original):
        self.replied = reply
        self.log(f'Bot reply received to "{original}": "{reply}"')

    def setUp(self):
        super().setUp()
        self.setUpApp(logging.DEBUG, simulate_translation=True)
        import server.telegram_bot
        self.bot = server.telegram_bot.TelegramBot(self.reply_handler)
        self.bot.run()
        self.replied = None

    def sleep_until(self, predicate, seconds):
        while seconds > 0 and not predicate(): 
            time.sleep(1)
            seconds -= 1
        return seconds

    def test_1_telegram_bot_start_stop_default(self):
        def start():
            self.assertIsNone(self.bot._user_id)
            r = self.bot.notify("Please /start the bot to proceed with the testcase (notification sent using default user ID)", parse_mode=None)
            self.assertIsNone(r)
            s = self.sleep_until(lambda: self.bot._user_id is not None, 30)
            self.assertGreater(s, 0)            
        def stop():
            self.assertIsNotNone(self.bot._user_id)
            r = self.bot.notify("Please /stop the bot to proceed with the testcase", parse_mode=None)
            self.assertIsNone(r)
            s = self.sleep_until(lambda: self.bot._user_id is None, 30)
            self.assertGreater(s, 0)            

        if self.bot._user_id:
            stop()
            start()
        else:
            start()
            stop()
            
    def test_2_telegram_bot_reply(self): # /start in TranslatePiBot telegram thread after starting the testcase
        s = self.sleep_until(lambda: ((self.bot._user_id is not None) or (self.bot.lastError is not None)), 30)
        self.assertGreater(s, 0)
        self.assertIsNone(self.bot.lastError)
        self.bot.notify("Please respond to this notification to complete the testcase")
        s = self.sleep_until(lambda: self.replied is not None, 30)
        self.assertGreater(s, 0)
        
