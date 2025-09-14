from datetime import datetime
import sys
import os
import io
from typing import Any, Literal
import pandas as pd
import contextlib
import requests
import urllib.request
import threading
from abc import ABC, abstractmethod
import logging
import logging.handlers
from _collections_abc import dict_items
import argparse
# project dependencies
sys.path.append('../../src')
import translators
import translation_content
import subtitles_utils
from server.api import (
    Endpoint,
    FIELD_SERVICES,
    FIELD_COOKIES,
    FIELD_ID,
    FIELD_STATUS,
    FIELD_MAX_SERVICES,
    FIELD_TEST,
    FIELD_ERROR,
    FIELD_CLASS,
    FIELD_RUNNING,
    FIELD_COMPLETION,
    FIELD_PROXIES,
    STATUS_RUNNING,
    STATUS_NOT_STARTED,
    JobClass,
    ALL_TRANSLATORS
)
# requirements
import streamlit as st
import streamlit.components.v1 as components
from streamlit_tree_select import tree_select

DEBUG = True
DEBUG_CONSOLE = False

LOG_NAME = "translatepi_client"
MIME_JSON = "application/json"

class RaiseExceptionArgumentParser(argparse.ArgumentParser):

    def error(self, message):
        self.print_help()
        raise ValueError(message)


class Handler (ABC):
    
    DIRECTIONS = ("earlier", "later", "text changes only")

    @staticmethod
    def read_content(fbc:translation_content.FileBasedContent) -> pd.DataFrame:
        status.write(f"Reading content {fbc.description()} from #{id(fbc)}...")
        assert fbc.input_file
        done = fbc.read(fbc.input_file)
        status.write("Done" if done else "already available, skipped")
        return fbc.content

    def fix_translation(self, fbc:translation_content.FileBasedContent) -> tuple[int,int,Literal["earlier", "later", "text changes only"]|None]:
        st.subheader("Manually fix Translated Content")
        fixed = st.data_editor(Handler.read_content(fbc), 
                               column_config=self.table_config(),
                               use_container_width=True)
        c1, c2, c3, c4, c5, c6 = st.columns([6, 5, 2, 5, 4, 3])
        size = len(fixed)
        minv = 1 if size > 0 else 0
        c1.write("##")
        c1.write("Adapt Greek content")
        shiftFirst = int(c2.number_input("first", min_value=minv, max_value=size, value=minv, key=1, label_visibility="collapsed"))
        c3.write("##")
        c3.write("to")
        shiftLast = int(c4.number_input("last", min_value=minv, max_value=size, value=size, key=2, label_visibility="collapsed"))
        shiftDir = c5.radio("direction", self.DIRECTIONS, index=1, label_visibility="collapsed")
        c6.write("##")
        if c6.button("Go!", use_container_width=True, type="primary"):
            fbc.content = fixed
            return shiftFirst, shiftLast, shiftDir
        else:
            return -1, -1, None

    def max_services(self):
        return 1

    def review_streaming(self, container, content:pd.DataFrame) -> None:
        container.dataframe(content,
                            column_config=self.table_config(),
                            use_container_width=True)
        self.last_content_len = len(content)
        self.last_translated_len = len(content.loc[content[translation_content.FileBasedContent.PD_COLUMN_GREEK_TEXT] != ""])

    def review_translation(self, selected_files:list[str]) -> bool:
        try:
            content = self.open_file(selected_files[0])
        except EOFError:
            st.warning("Could not open file to review (still busy by the translator?)", icon="⚠️")
            return False
        first,last,inc = self.fix_translation(content)
        if inc != None:
            if inc != "text changes only":
                content.shift_translated(first, last, inc)
            content.onPersist(None)
            if not translation_content.DEBUG_READ_ONLY:
                st.rerun()
        return True
                
    def _upload_file(self, path:str) -> str|None:
        ext = self.file_extensions()
        if ext:
            file = st.file_uploader("Upload new file", type=ext)
            if file:
                filename = path + "/" + file.name
                if not os.path.isfile(filename):
                    if not os.path.exists(path):
                        os.makedirs(path)
                    status.write(f"Storing uploaded file: {filename}")
                    with open(filename, "wb") as f:
                        f.write(file.getvalue())
                return filename
        return None

    def upload_file(self) -> str|None:
        return self._upload_file(upload_path) if upload_path else None
    
    @abstractmethod
    def file_extensions(self) -> list[str]:
        return []
    
    @abstractmethod
    def exclusion_extensions(self) -> list[str]:
        return []

    @abstractmethod
    def table_config(self) -> dict:
        return {}
    
    @abstractmethod
    def open_file(self, filename) -> translation_content.FileBasedContent:
        pass


class SubtitlesHandler (Handler):
    
    def _subtitles_hash(self, subtitles:list) -> int:
        hashSub = 51
        for x in subtitles:
            hashSub += hash(x.start) + hash(x.content)
        return hashSub

    def file_extensions(self) -> list[str]:
        return [".srt"]
    
    def exclusion_extensions(self) -> list[str]:
        return [subtitles_utils.SUBTITLES_DIR_EXT, translation_content.FileBasedContent.original_content_suffix(".srt")]
    
    def table_config(self) -> dict:
        return {translation_content.Subtitles.PD_COLUMN_TIMESTAMP_START:None, translation_content.Subtitles.PD_COLUMN_TIMESTAMP_END:None}

    def open_file(self, filename) -> translation_content.FileBasedContent:
        return translation_content.Subtitles(filename, signature=JobClass.SUBTITLES.value.SIGNATURE, read_only=True)


class EbookHandler (Handler):
    
    def file_extensions(self) -> list[str]:
        return [".epub", ".mobi"]
    
    def exclusion_extensions(self) -> list[str]:
        return [translation_content.FileBasedContent.original_content_suffix(".epub")]

    def table_config(self) -> dict:
        return {translation_content.Ebook.PD_COLUMN_PARAGRAPH:None}

    def open_file(self, filename) -> translation_content.FileBasedContent:
        return translation_content.Ebook(filename, signature=JobClass.EBOOK.value.SIGNATURE, read_only=True)
    
    def review_translation(self, selected_files:list[str]) -> bool:
        if st.button("Review E-book"):
            return super().review_translation(selected_files)
        return False


class HtmlHandler (EbookHandler):
    
    def file_extensions(self) -> list[str]:
        return [".html", ".htm"]
    
    def exclusion_extensions(self) -> list[str]:
        return [translation_content.FileBasedContent.original_content_suffix(".html"),
                translation_content.FileBasedContent.original_content_suffix(".htm")]

    def open_file(self, filename) -> translation_content.FileBasedContent:
        return translation_content.HtmlPage(filename, signature=JobClass.HTML.value.SIGNATURE, read_only=True)
    
    
@st.cache_data(ttl=120)
def get_request(endpoint:str) -> Any:
    response = requests.get(endpoint)
    if response.status_code != 200:
        st.error(response.text, icon="⚠️")
    else:
        return response.json()
    
def process_response(response) -> int:
    if response.status_code < 200 or response.status_code >= 300:
        st.error(response.text, icon="⚠️")
    else:
        st.info(response.text, icon="ℹ️")
    return response.status_code

def invalidate_cache(title="Refresh"):
    if st.button(title, use_container_width=True):
        st.cache_data.clear()
        st.rerun()
        
def get_service_options(configuration:list[dict[str,Any]], items:dict_items, service:dict, detailed_lists:bool, parent:str|None=None) -> list[pd.DataFrame]:
    dfs = []
    for option, _ in items:
        path = (parent + "." if parent else "") + option
        value = service[parent].get(option) if parent else service.get(option)
        if DEBUG:
            status.write(f"Getting {option}: {type(value)} {value}")
        if isinstance(value, set) or isinstance(value, list):
            if detailed_lists:
                dfs.append(pd.DataFrame({option: [str(item) for item in value]}))
            else:
                configuration.append({"Option": path, "Value": str(list(value))})
        elif isinstance(value, dict):
            get_service_options(configuration, value.items(), service, detailed_lists, parent=option)
        elif value is None:
            continue
        else:
            configuration.append({"Option": path, "Value": str(value)})
    return dfs
            
def set_service_options(service:dict, configuration:pd.DataFrame, provider:str):
    for _, row in configuration.iterrows():
        option = row.Option
        if (parent_pos := option.find(".")) > -1:
            parent = option[:parent_pos]
            if parent not in service:
                service[parent] = {}
            collection = service[parent]
            option = option[parent_pos + 1:]
            default = translators.DEFAULT_CONFIGURATION_OPTIONS[provider][parent][option]
        else:
            collection = service
            default = translators.DEFAULT_CONFIGURATION_OPTIONS[provider][option]
        value = row.Value
        if value == "None":
            collection[option] = None
        elif isinstance(default, bool):
            collection[option] = value.lower() == "true"
        elif isinstance(default, int):
            collection[option] = int(value)
        elif isinstance(default, float):
            collection[option] = float(value)
        elif isinstance(default, list):
            collection[option] = [(None if x == "None" else x) for x in eval(value)]
        elif isinstance(default, set):
            collection[option] = {(None if x == "None" else x) for x in eval(value)}
        else:
            collection[option] = value
        if DEBUG:
            status.write(f"Setting {provider}.{option}: {type(default)}.{collection[option]}")

@st.cache_data(ttl=120)
def read_file_tree(search_path:str, extensions:list, exclusions:list) -> list:
    return subtitles_utils.fileTree(search_path, extensions, exclude_suffixes=exclusions)
        
def optional_argument(prefix:str) -> str|None:
    if any(path.startswith(prefix) for path in search_paths):
        for path in search_paths:
            if path.startswith(prefix):
                search_paths.remove(path)
                return path
    return None


def main(clazz:str) -> None:
    title = "TranslatePi " + clazz.capitalize()
    st.set_page_config(page_title=title, layout="wide")
    st.title(title)
    now = datetime.now()
    if DEBUG_CONSOLE:
        print()
        print('*****************************************')
        print(now)
        print('*****************************************')
        print()
    if clazz == str(JobClass.SUBTITLES):
        handler = SubtitlesHandler()
    elif clazz == str(JobClass.EBOOK):
        handler = EbookHandler()
    elif clazz == str(JobClass.HTML):
        handler = HtmlHandler()
    else:
        raise RuntimeError("Unknown translation class specified: " + clazz)

    st.subheader("Console")
    global status
    status = st.status("Script Output")
    status.write(now)

    invalidate_cache("Refresh Status from server")

    KEY_SERVICE = "Service to configure"
    KEY_NEW_SERVICE = "Add new service:"
    ID_NEW_SERVICE = "(add new)"
    services = get_request(Endpoint.SERVICES.url())
    with st.expander(f"Translation Services"):
        s1,s2 = st.columns([1, 4])
        names = [ID_NEW_SERVICE] + [x[FIELD_ID] for x in services]
        statuses = [""] + [x[FIELD_STATUS] for x in services]
        selected = st.session_state.get(KEY_SERVICE)
        serviceid = s1.radio(KEY_SERVICE, names, captions=statuses, index=selected)
        if selected:
            del st.session_state[KEY_SERVICE]
        if serviceid:
            existingService = (serviceid != ID_NEW_SERVICE)
            if existingService:
                s2.subheader(serviceid)
                service = get_request(Endpoint.SERVICES.url(service=serviceid))
                provider = service[FIELD_CLASS]
                if service[FIELD_ERROR]:
                    s2.write("__" + service[FIELD_ERROR] + "__")
                cookies = service[FIELD_COOKIES]
                proxies = pd.DataFrame({"Proxies": service[FIELD_PROXIES]}, index=range(1, len(service[FIELD_PROXIES]) + 1)) if service[FIELD_PROXIES] else pd.DataFrame(columns=["Proxies"])
                del service[FIELD_COOKIES]
                s2.write(service)
            else:
                serviceid = s2.text_input(KEY_NEW_SERVICE, value=st.session_state.get(KEY_NEW_SERVICE, datetime.now().strftime("serv_%m%d-%H%M%S")))
                if serviceid:
                    st.session_state[KEY_NEW_SERVICE] = serviceid
                provider = s2.radio("Service Provider", ALL_TRANSLATORS)
                cookies = []
                proxies = None
                service = None
        if serviceid:
            lists = None
            json = {FIELD_ID:serviceid,
                    FIELD_TEST:True}
            if provider:
                configuration = []
                if service:
                    lists = get_service_options(configuration, translators.DEFAULT_CONFIGURATION_OPTIONS[provider].items(), service, s2.checkbox("Show lists in own tables", value=True))
                if configuration:
                    new_config = s2.data_editor(pd.DataFrame(configuration), 
                                                column_config={"_index":None, "Option": st.column_config.TextColumn(disabled=True), "Value": st.column_config.TextColumn(disabled=False)},
                                                use_container_width=True)
                    if new_config is not None:
                        set_service_options(json, new_config, provider)
                if service:
                    assert lists is not None
                    for i in range(len(lists)):
                        lists[i] = s2.data_editor(lists[i],
                                                 num_rows="dynamic",
                                                 hide_index=False,
                                                 use_container_width=True)
                    proxies = s2.data_editor(proxies,
                                                 num_rows="dynamic",
                                                 hide_index=False,
                                                 column_config={"Proxies": st.column_config.TextColumn(disabled=False)},
                                                 use_container_width=True)
            if "anon" not in serviceid.lower():
                c1,c2 = s2.columns([4, 1])
                c2.write("##")
                oldCookiesText = translators.cookiesText(cookies)
                sendCookies = c1.checkbox("Specify cookies for web service")
                cookiesText = c1.text_area("Cookies", height=60, value=oldCookiesText) if sendCookies else None
                if cookiesText is None:
                    status.write("No cookies specified!")
                    cookiesText = ""
                else:
                    status.write("CookiesText: " + cookiesText)
            else:
                cookiesText = ""
                sendCookies = False
            if provider:
                json[FIELD_CLASS] = provider
                if "openai" in provider.lower():
                    json[FIELD_TEST] = False
            status.write("Service to configure:")
            status.write(json)
            c1,c2,c3 = s2.columns([2, 1, 1])
            start = c1.button("Configure and (Re-)Start service", type="primary")
            stop = c2.button("Configure and Stop service")
            delete = c3.button("Delete service") if existingService else None
            if start:
                json[FIELD_STATUS] = STATUS_RUNNING
            if stop:
                json[FIELD_STATUS] = STATUS_NOT_STARTED
            if start or stop:
                cookies = translators.parseCookies(cookiesText)
                if sendCookies:
                    json[FIELD_COOKIES] = cookies
                if proxies is not None:
                    json[FIELD_PROXIES] = list(proxies.Proxies)
                if lists is not None:
                    for l in lists:
                        field = l.columns[0]
                        json[field] = [(None if x == "None" else x) for x in l[field]]
                        if DEBUG:
                            status.write(f"Setting {provider}.{field} list: {json[field]}")
                if KEY_NEW_SERVICE in st.session_state:
                    del st.session_state[KEY_NEW_SERVICE]
                response = requests.post(Endpoint.SERVICES.url(), 
                    json=json,
                    headers={'Content-Type': MIME_JSON})
                process_response(response)
                if existingService:
                    st.session_state[KEY_SERVICE] = names.index(serviceid)
                st.cache_data.clear()
                if not DEBUG:
                    st.rerun()
            if delete:
                response = requests.delete(Endpoint.SERVICES.url(service=serviceid))
                process_response(response)
                st.cache_data.clear()
                st.rerun()

    done = get_request(Endpoint.DONE.url(jobclass=clazz))
    if done:
        with st.expander("Completed Translations"):
            st.write(done)
            if st.button("Purge Completed", type="secondary"):
                response = requests.delete(Endpoint.DONE.url(jobclass=clazz))
                process_response(response)
                st.cache_data.clear()
    else:
        st.caption("No Completed Translations")

    pending = get_request(Endpoint.PENDING.url(jobclass=clazz))
    queue = [f"**{x[FIELD_ID]}** {str(x[FIELD_SERVICES]) if FIELD_SERVICES in x else ''}" for x in pending]
    names = [x[FIELD_ID] for x in pending]
    if queue:
        with st.expander("Pending Translations"):
            queue_selection = st.radio("Priority list", queue)
            if queue_selection:
                c1, c2, c3 = st.columns([1, 1, 2])
                i = queue.index(queue_selection)
                if (up := c1.button("Move Up", type="primary", disabled=(i==0))) or (c2.button("Move Down", type="primary", disabled=(i==len(queue)-1))):
                    itemToTakePrioOver = names[i-1] if up else (names[i+2] if i < len(queue) - 2 else "")
                    response = requests.put(Endpoint.PENDING.url(jobclass=clazz, job=names[i]), 
                                            json={FIELD_ID:itemToTakePrioOver, FIELD_CLASS:clazz},
                                            headers={'Content-Type': MIME_JSON})
                    process_response(response)
                    invalidate_cache()
                if c3.button("Delete Selected", type="secondary"):
                    response = requests.delete(Endpoint.PENDING.url(jobclass=clazz, job=names[i]))
                    process_response(response)
                    invalidate_cache()
    else:
        st.caption("No Pending Translations")

    running = get_request(Endpoint.RUNNING.url())
    running = [x for x in running if x[FIELD_CLASS] != str(JobClass.TEST)]
    names = [x[FIELD_ID] for x in running]
    statuses = [x[FIELD_CLASS] for x in running]
    if len(running) > 0:
        with st.expander("Translations In Progress:"):
            s1,s2 = st.columns([1, 4])
            name = s1.radio("Running Jobs", names, captions=statuses)
            if name:
                s2.subheader(name)
                runningJob = running[names.index(name)]
                s2.write("__" + runningJob[FIELD_STATUS] + "__")
                s2.write(runningJob)
                if FIELD_COMPLETION in runningJob:
                    pos = f"@ __{runningJob[FIELD_COMPLETION][translation_content.Content.COMPLETION_TRANSLATED]} translated, {runningJob[FIELD_COMPLETION][translation_content.Content.COMPLETION_SKIPPED]} skipped / {runningJob[FIELD_COMPLETION][translation_content.Content.COMPLETION_TOTAL]} total entries__"
                else:
                    pos = ""
                s2.write(f"{runningJob[FIELD_CLASS] if runningJob[FIELD_CLASS] != clazz else ''} {runningJob[FIELD_ID]}: __{runningJob[FIELD_STATUS]}__ " + pos)
                if runningJob[FIELD_CLASS] == clazz:
                    serviceid = s2.radio("Services", runningJob[FIELD_RUNNING])
                    if serviceid:
                        t1 = None
                        t2 = None
                        live = s2.empty()
                        progressContainer = s2.empty()
                        progressBot = s2.empty()
                        key1 = 12345
                        key2 = 67890
                        liveness = True
                        while liveness:
                            liveness = False
                            ENDPOINT_SCRIPT = Endpoint.SCRIPT.url(service=serviceid)
                            ENDPOINT_CONTENT = Endpoint.CONTENT.url(service=serviceid)
                            if DEBUG_CONSOLE:
                                s = st.session_state[ENDPOINT_SCRIPT] if ENDPOINT_SCRIPT in st.session_state else "(script idling)"
                                c = st.session_state[ENDPOINT_CONTENT] if ENDPOINT_CONTENT in st.session_state else "(content idling)"
                                print(f"Threads status: {s}, {c}")
                            if ((ENDPOINT_SCRIPT in st.session_state and ENDPOINT_CONTENT in st.session_state) and not (st.session_state[ENDPOINT_SCRIPT].is_set() and st.session_state[ENDPOINT_CONTENT].is_set()) 
                                    and live.button("Stop streaming", use_container_width=True, key=key1)):
                                if DEBUG_CONSOLE:
                                    print(f"Interrupting streaming")
                                st.session_state[ENDPOINT_SCRIPT].set()
                                st.session_state[ENDPOINT_CONTENT].set()
                                key1 += 1
                                liveness = True
                            elif ((ENDPOINT_SCRIPT not in st.session_state or st.session_state[ENDPOINT_SCRIPT].is_set()) and (ENDPOINT_CONTENT not in st.session_state or st.session_state[ENDPOINT_CONTENT].is_set())
                                    and live.button("Start streaming bot progress", type="primary", key=key2)):
                                def streamThread(endpoint, event, action):
                                    with urllib.request.urlopen(endpoint) as response:
                                        for content in iter(lambda: response.readline(), b''):
                                            action(content)
                                            if event.is_set():
                                                if DEBUG_CONSOLE:
                                                    print(f"Interrupt heard from {endpoint}!")
                                                response.close()
                                                break
                                    event.clear()
                                def startStreaming(endpoint, action):
                                    event = threading.Event()
                                    thread = threading.Thread(target=streamThread, args=(endpoint, event, action))
                                    st.runtime.scriptrunner.add_script_run_ctx(thread) # type: ignore
                                    st.session_state[endpoint] = event
                                    thread.start()
                                    return thread
                                def writeScript(text):
                                    if len(text) == 0 or text[0] == "[" or text[0] == "{":
                                        progressBot.text(text)
                                    else:
                                        progressBot.write(subtitles_utils.escape_markdown(text))
                                t1 = startStreaming(ENDPOINT_SCRIPT, 
                                    lambda x: writeScript(f"{x.decode('utf-8')}\nTranslation progress: {handler.last_translated_len} / {handler.last_content_len}" 
                                                          if hasattr(handler, "last_translated_len") else x.decode("utf-8")))
                                t2 = startStreaming(ENDPOINT_CONTENT, 
                                    lambda x: handler.review_streaming(progressContainer, pd.read_json(io.StringIO(x.decode("utf-8")), orient="split")))
                                key2 += 1
                                liveness = True
                        c1, c2, c3 = st.columns([1, 1, 1])
                        if len(runningJob[FIELD_RUNNING]) > 1 and c1.button("Remove From Service", type="secondary"):
                            response = requests.delete(Endpoint.RUNNING.url(service=serviceid))
                            process_response(response)
                            st.cache_data.clear()
                    else:
                        c1, c2, c3 = s2.columns([1, 1, 1])
                        t1 = None
                        t2 = None
                    if c2.button("Abort Translation", type="secondary"):
                        response = requests.delete(Endpoint.RUNNING.url(jobclass=runningJob[FIELD_CLASS], job=runningJob[FIELD_ID]))
                        process_response(response)
                        st.cache_data.clear()
                    c3.markdown(f'<a href="{endpoint_url}/debug" target="_blank">Click here to open debug output</a>', unsafe_allow_html=True)
                    if t1:
                        t1.join()
                    if t2:
                        t2.join()
    else:
        st.caption("No Running Translations")
    
    with st.expander("Submit New Translations"):
        st.subheader(f"Select {clazz} files or directories")
        if (uploaded := handler.upload_file()):
            selected_files = [uploaded]
        else:
            file_tree = []
            extensions = handler.file_extensions()
            exclusions = handler.exclusion_extensions()
            for search_path in search_paths:
                file_tree = file_tree + read_file_tree(search_path, extensions, exclusions)
            selected_subtitles = tree_select(file_tree)
            selected_files = [x for x in selected_subtitles["checked"] if subtitles_utils.fileIsType(x, handler.file_extensions())]
        st.subheader("Last Selected Files")
        st.write(selected_files)
        selections = len(selected_files)
        if selections > 0:
            c1, c2 = st.columns([1, 1])
            providers = c1.multiselect("Service Providers", ALL_TRANSLATORS)
            max_services = c2.number_input("Max Concurrent Services", min_value=1, value=handler.max_services())
            if st.button("Add to Translation queue", type="primary"):
                if translation_content.DEBUG_READ_ONLY:
                    st.warning("DEBUG_READ_ONLY, skipping updating subtitles", icon="⚠️")
                for selected_file in selected_files:
                    json = {FIELD_ID:selected_file, 
                            FIELD_CLASS:clazz, 
                            FIELD_MAX_SERVICES:max_services}
                    if providers:
                        json[FIELD_SERVICES] = providers
                    response = requests.post(Endpoint.ROOT.url(), 
                                             json=json,
                                             headers={'Content-Type': MIME_JSON})
                    process_response(response)

        if selections == 1:
            start = datetime.now()
            if handler.review_translation(selected_files):
                status.write(f"Render content took {(datetime.now() - start).total_seconds()} sec")

    status.update(state="complete")

if __name__ == "__main__":
    parser = RaiseExceptionArgumentParser(description="TranslatePi Client")
    parser.add_argument("clazz", help="Translation class (subtitles, ebook or html)")
    parser.add_argument("search_paths", nargs="+", help="List of search paths")
    parser.add_argument("upload=/path/to", nargs="?", help="A (sub-)directory under search_paths where user could upload local files")
    parser.add_argument("endpoint_url", nargs="?", help="Optional endpoint URL (default is http://127.0.0.1:19999)")
    parser.add_argument("testing", nargs="?", const=True, default=False, help="Enable testing mode (use standard output instead of log file)")
    args = parser.parse_args()
    clazz = args.clazz
    search_paths = args.search_paths
    if "testing" in search_paths:
        DEBUG_CONSOLE = True
        search_paths = [path for path in search_paths if path != "testing"]
    endpoint_url = optional_argument("http") or "http://127.0.0.1:19999"
    upload_path = optional_argument("upload=")
    if upload_path:
        upload_path = upload_path[7:]
    translatorLogger = logging.getLogger(translation_content.LOG_NAME)
    if DEBUG_CONSOLE:
        LOG_HANDLER = logging.StreamHandler()
    else:
        LOG_HANDLER = logging.handlers.WatchedFileHandler("../../client/" + LOG_NAME + ".log", mode="w", encoding='utf8')
    LOG_HANDLER.setFormatter(logging.Formatter('%(asctime)s|%(name)s|%(levelname)s|%(message)s'))
    translatorLogger.addHandler(LOG_HANDLER)
    translatorLogger.propagate = False
    translatorLogger.setLevel(logging.DEBUG)
    translation_content.initLogger(logger=translatorLogger, debug_console=DEBUG_CONSOLE) # type: ignore
    Endpoint.init_from_url(endpoint_url)
    if DEBUG_CONSOLE:
        print("*** TESTING MODE, " + __file__ + " running off: " + os.getcwd())
        main(clazz)
    else:        
        with open('../../client/translatepi_client_output.log', 'w') as o:
            with contextlib.redirect_stdout(o):
                main(clazz)
                
