import sys
import os
import logging
import pprint
# project dependencies
sys.path.append('../../src')
from server.api import *
import server.globals as serv
from server.worker import Workers
from translators import Translator
sys.path.append('../../server')
import translate_pi_server_config # type: ignore
# requirements
from flask import Flask, request, Response

MESSAGE_SERVICE_NOT_FOUND = 'Service "{}" not found'

if __name__== '__main__':
    if '--testing' in sys.argv:
        serv.TESTING = True
if serv.TESTING:
    print("*** TESTING MODE, " + __file__ + " running off: " + os.getcwd())
app = Flask(__name__)   # Flask constructor 
wsgi_app = app.wsgi_app # Make the WSGI interface available at the top level so WSGI can get it.
if serv.TESTING:
    serv.initLogger(logging.DEBUG, console_log=True)
    serv.DEBUG_SKIP_NOTIFICATIONS = True
else:
    serv.initLogger(translate_pi_server_config.LOGGING_LEVEL, console_log=False)
logging.basicConfig(handlers=[serv.LOG_HANDLER])
Endpoint.initLogger(serv.LOGGER)

@app.route(Endpoint.DEBUG.template(""), methods = ['GET'])
def debug():
    serv.LOGGER.debug("Starting debug streaming...")
    return Response(Translator.streamDebug(), mimetype=MIME_SCRIPT)

@app.route(Endpoint.SCRIPT.template("service"), methods = ['GET'])
def script(service:str):
    worker = Workers.getIfExists(service)
    if not worker:
        return MESSAGE_SERVICE_NOT_FOUND.format(service), 404
    serv.LOGGER.debug(f'Starting script streaming of "{service}"...')
    if not (currentJob := worker.runningJob) or not (translator := currentJob.translator(service, running_only=True)):
        return Response(status=200, mimetype=MIME_SCRIPT)
    return Response(translator.streamScript(), mimetype=MIME_SCRIPT)
        
@app.route(Endpoint.CONTENT.template("jobclass", "job"), methods = ['GET'])
def content_jobclass_job(jobclass:str, job:str):
    job = Endpoint.unquote(job)
    serv.LOGGER.info(f'Getting content of {jobclass} job "{job}"')
    j = JobClass.jobFromDescription({FIELD_ID:job, FIELD_CLASS:jobclass})
    queued = serv.jobsDone.processIf(lambda x: x == j, 
                                     lambda x: content.serialize() if (content := x.content) is not None else {})
    if len(queued) > 0:
        return Response(queued[-1], mimetype=MIME_CONTENT)
    return f'{jobclass} job "{job}" not found', 404

@app.route(Endpoint.CONTENT.template("service"), methods = ['GET'])
def content_service(service:str):
    worker = Workers.getIfExists(service)
    if not worker:
        return MESSAGE_SERVICE_NOT_FOUND.format(service), 404
    serv.LOGGER.debug(f'Starting content streaming of "{service}"...')
    if not (currentJob := worker.runningJob) or not (translator := currentJob.translator(service, running_only=True)):
        return Response(status=200, mimetype=MIME_SCRIPT)
    return Response(translator.streamContent(), mimetype=MIME_CONTENT)

@app.route(Endpoint.RUNNING.template("jobclass", "job"), methods = ['GET', 'DELETE'])
def running_jobclass_job(jobclass:str, job:str):
    job = Endpoint.unquote(job)
    serv.LOGGER.debug(f"Managing {jobclass} job {job}: {request.method}")
    j = JobClass.jobFromDescription({FIELD_ID:job, FIELD_CLASS:jobclass})
    if j:
        if request.method == 'DELETE': 
            if any(aborted := Workers.processIf(lambda x : x.runningJob == j,
                                                lambda x : x.abortRunningJob())):
                return f'Requested {jobclass} job "{job}" to stop from {len(aborted)} running services', 202
        else: 
            running = Workers.processIf(lambda x: x.runningJob == j, 
                                        lambda x: x.runningJob.description())
            if len(running) >= 1:
                return running[0]
    return f'{jobclass} job {job} not found', 404
            
@app.route(Endpoint.RUNNING.template("service"), methods = ['GET', 'DELETE'])
def running_service(service:str):
    worker = Workers.getIfExists(service)
    if not worker:
        return MESSAGE_SERVICE_NOT_FOUND.format(service), 404
    serv.LOGGER.debug(f"Managing running job of service {service}: {request.method}")
    if request.method == 'DELETE':
        if (currentJob := worker.abortRunningJob()):
            return f'Requested "{currentJob.id}" to stop from {service}', 202
        else:
            return f'No job running by "{service}"', 404
    else:
        return JobClass.descriptionFromJob(worker.runningJob, worker.id)
    
@app.route(Endpoint.RUNNING.template(""), methods = ['GET'])
def running():
    workers = Workers().values() # type: ignore
    jobs = {job for worker in workers if (job := worker.runningJob)}
    return [x.description() for x in jobs]

@app.route(Endpoint.SERVICES.template("service"), methods = ['GET', 'DELETE'])
def services_service(service:str):
    worker = Workers.getIfExists(service)
    if not worker:
        return MESSAGE_SERVICE_NOT_FOUND.format(service), 404
    serv.LOGGER.debug(f"Managing service {service}: {request.method}")
    if request.method == 'DELETE':
        worker.destroy()
        return f'Requested "{service}" to stop and delete', 202
    else:
        return worker.description()

@app.route(Endpoint.SERVICES.template(""), methods = ['GET', 'POST'])
def services():
    serv.LOGGER.debug(f"Managing services: {request.method}")
    if request.method == 'POST':
        json = request.json
        if not json:
            return 'Service description missing', 400
        return configure_service(json)
    else:
        workers = Workers().values() # type: ignore
        return [x.summary() for x in workers]
    
@app.route(Endpoint.DONE.template("jobclass"), methods = ['GET', 'DELETE'])
def done(jobclass:str):
    serv.LOGGER.debug(f"Managing done {jobclass} jobs: {request.method}")
    if request.method == 'DELETE':
        removed = len(serv.jobsDone.removeIf(lambda x: x.isType(jobclass)))
        return f"Purged {removed} jobs", 200
    else:
        return serv.jobsDone.processIf(lambda x: x.isType(jobclass), 
                                       lambda x: x.description())

@app.route(Endpoint.PENDING.template("jobclass", "job"), methods = ['GET', 'DELETE', 'PUT'])
def pending_jobclass_job(jobclass:str, job:str):
    job = Endpoint.unquote(job)
    serv.LOGGER.debug(f"Managing pending {jobclass} job {job}: {request.method}")
    try:
        j = JobClass.jobFromDescription({FIELD_ID:job, FIELD_CLASS:jobclass})
    except Exception as e:
        return str(e), 400
    if request.method == 'DELETE': 
        if serv.jobs.remove(j):
            return f'{jobclass} job "{job}" removed from queue', 200
    elif request.method == 'PUT': 
        if not request.json:
            return 'Service description to prioritize over missing', 400
        serv.LOGGER.debug(f"...prioritized over {request.json}")
        if serv.jobs.moveBefore(j, JobClass.jobFromDescription(request.json)):
            return f'{jobclass} job "{job}" moved', 200
    else: 
        queued = serv.jobs.processIf(lambda x: x == j, 
                                     lambda x: x.description())
        if len(queued) >= 1:
            return queued[0]
    return f'{jobclass} job "{job}" not found', 404
            
@app.route(Endpoint.PENDING.template("jobclass"), methods = ['GET'])
def pending_jobclass(jobclass:str):
    serv.LOGGER.debug(f"Listing all {jobclass} jobs")
    return serv.jobs.processIf(lambda x: x.isType(jobclass), 
                               lambda x: x.summary())
    
@app.route(Endpoint.ROOT.template(""), methods = ['GET', 'POST'])
def root():
    if request.method == 'POST':
        item = request.json
        if not item:
            return 'Job description missing', 400
        item[FIELD_SOURCE_LANGUAGE] = translate_pi_server_config.SOURCE_LANGUAGE
        item[FIELD_TARGET_LANGUAGE] = translate_pi_server_config.TARGET_LANGUAGE
        serv.LOGGER.info(f"New job: {item}")
        try:
            job = JobClass.jobFromDescription(item)
        except Exception as e:
            return str(e), 400
        with Workers.frozen() as workers:
            if (job not in [x.runningJob for x in workers.values()]) and serv.jobs.putUnique(job):
                return f'{item[FIELD_CLASS]} job "{item[FIELD_ID]}" queued', 200
            else:
                return f'{item[FIELD_CLASS]} job "{item[FIELD_ID]}" already queued', 409
    else:
        serv.LOGGER.debug(f"Listing all jobs")
        notifier = Workers.notifier(restart=False)
        workers = Workers().values() # type: ignore
        return {FIELD_ID:serv.APP_NAME,
                FIELD_NOTIFIER:notifier.name if notifier and notifier.name else None,
                FIELD_DEBUG:serv.isDebug(),
                FIELD_PENDING:serv.jobs.processIf(lambda _: True, 
                                                  lambda x: x.summary()), 
                FIELD_SERVICES:[x.summary() for x in workers]}
    
def configure_service(json:dict) -> tuple[str,int]:
    password = json.get(FIELD_PASSWORD, None)
    if password:
        json[FIELD_PASSWORD] = "*" * len(password)
    serv.LOGGER.debug("Configure service considering: " + pprint.pformat(json, compact=True))
    json.pop(FIELD_PASSWORD, None)
    ident = json.pop(FIELD_ID, SERVICE_ANON)
    test = json.pop(FIELD_TEST, True) and not serv.TESTING
    cookies = json.pop(FIELD_COOKIES, None)
    provider = json.pop(FIELD_CLASS, None)
    status = json.pop(FIELD_STATUS, STATUS_RUNNING)
    try:
        worker:Workers = Workers(ident, provider=provider, password=password, cookies=cookies, **json) # type: ignore
    except Exception as e:
        return str(e), 400
    if status == STATUS_RUNNING:
        serv.LOGGER.info(f"(Re-)starting service {ident}{' with test job' if test else ''}, using {len(cookies) if cookies is not None else 0} cookies")
        if worker.run(test):
            if cookies and len(cookies) > 0:
                return f'"{ident}" started, using {len(cookies)} bot cookies', 200
            else:
                return f'"{ident}" started, without bot cookies', 200
        else:
            return f'"{ident}" already running', 202
    else:
        serv.LOGGER.info(f"Requesting service {ident} to stop, using cookies: {cookies}")
        worker.stop()
        return f'Requested "{ident}" to stop', 202
    

for translator, params in translators.DEFAULT_CONFIGURATION_OPTIONS.items():
    for param in params.keys():
        value = serv.translator_config(translator, param)
        if value is not None:
            translators.DEFAULT_CONFIGURATION_OPTIONS[translator][param] = value
for service in translate_pi_server_config.SERVICES:
    message, status = configure_service(service)
    assert status >= 200 and status < 300, message
if __name__== '__main__':
    app.run(host=translate_pi_server_config.FLASK_HOST, port=translate_pi_server_config.FLASK_PORT)
        