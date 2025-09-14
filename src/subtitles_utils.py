import subprocess
import re
from typing import Tuple
import os
import pprint

ORIGINAL_FILE_SUFFIX = ".original"
SUBTITLES_DIR_EXT = ".subtitles"
SUBTITLES_INDEX = "/cache.pickle"

def escape_markdown(text:str, skip:str=""):
    MD_SPECIAL_CHARS = r"\`*_{}[]()#+-.!|="
    for char in MD_SPECIAL_CHARS:
        if char in skip:
            continue
        text = text.replace(char, "\\"+char)
    return text

def fileIsType(file:str, ext:list[str]) -> bool:
    for extension in ext:
        if file.endswith(extension):
            return True
    return False

def openUnknownFile(file:str, mode:str, fileAction, *fileActionArgs, **fileActionKwArgs) -> tuple:
    f = None
    try:
        f = open(file, mode)
        return f, fileAction(f, *fileActionArgs, **fileActionKwArgs)
    except (UnicodeDecodeError, UnicodeEncodeError) as e1:
        if (f != None):
            f.close()
        try:
            f = open(file, mode, encoding="utf8")
            return f, fileAction(f, *fileActionArgs, **fileActionKwArgs)
        except (UnicodeDecodeError, UnicodeEncodeError) as e2:
            if (f != None):
                f.close()
            f = open(file, mode, encoding="iso8859_7")
            return f, fileAction(f, *fileActionArgs, **fileActionKwArgs)
        
def extract_subtitles_mkvtoolnix(mkv_file:str, output_basename:str|None=None, language:str="en", dry_run:bool=False, convert_to_srt:bool=True) -> Tuple[str|None, str]:
    try:
        mkvinfo_command = ["mkvinfo", mkv_file]
        mkvinfo_result = subprocess.run(mkvinfo_command, capture_output=True, text=True)
        output = mkvinfo_result.stdout
        subtitle_tracks = []
        current_track = None
        track_language = None
        codec = None
        track_type_subtitles = None
        for line in output.splitlines():
            if re.search(r'\+ Track$', line):
                current_track = None
                track_language = None
                codec = None
                track_type_subtitles = None
            if re.search(r'\+ Track type: subtitles', line):
                track_type_subtitles = True
            if track_number_match := re.search(r'\+ Track number: (\d+) \(track ID for mkvmerge & mkvextract: (\d+)\)', line):
                current_track = track_number_match.group(2)
            if language_match := re.search(r'\+ Language .*: (\w+)', line):
                track_language = language_match.group(1)
            if codec_match := re.search(r'\+ Codec ID: (.*)', line):
                codec = codec_match.group(1).lower()
            if (track_type_subtitles and
                current_track and 
                track_language and (language in track_language) and
                codec):
                    subtitle_tracks.append((current_track, codec))
        if not subtitle_tracks:
            return None, "File not found or no subtitle tracks inside\n" + output
        output_file = output_basename or mkv_file.rsplit('.', 1)[0]
        codec = subtitle_tracks[0][1]
        if codec and "ass" in codec:
            output_file += ".ass"
        elif codec and "utf8" in codec:
            output_file += ".srt"
        else:
            return None, f"Unknown subtitles codec ({codec})\n" + output
        if dry_run:
            return output_file, output
        mkvextract_command = ["mkvextract", "tracks", mkv_file, f"{subtitle_tracks[0][0]}:{output_file}"]
        mkvextract_result = subprocess.run(mkvextract_command, capture_output=True, text=True)
        if mkvextract_result.returncode != 0:
            output += '\n' + mkvextract_result.stdout
            return None, output
        if convert_to_srt:
            if output_file[-4:] == ".ass":
                output_file = assToSrt(output_file)
        return output_file, output
    except FileNotFoundError:
        return None, "mkvtoolnix not installed"

def extract_subtitles(media_file:str, output_basename:str|None=None, language:str="eng", dry_run:bool=False, convert_to_srt:bool=True) -> Tuple[str|None, str]:
    try:
        info_command = ["ffmpeg", "-i", media_file]
        info_result = subprocess.run(info_command, capture_output=True, text=True)
        output = info_result.stdout + "\n" + info_result.stderr
        subtitle_tracks = []
        current_track = None
        codec = None
        track_language = None
        for line in output.splitlines():
            if track_number_match := re.search(r'Stream #(\d+:\d+).*: Subtitle: ([\w]+)', line):
                current_track = track_number_match.group(1)
                codec = track_number_match.group(2).lower()
                metadata_lines = output.splitlines()
                track_language = "und"  # Default to undetermined if not found
                for metadata_line in metadata_lines:
                    if metadata_line.strip().startswith(f"Stream #{current_track}"):
                        if language_match := re.search(r'\((\w+)\)', metadata_line):
                            track_language = language_match.group(1).lower()
                            break
                if (language in track_language) and codec:
                    subtitle_tracks.append((current_track, codec))
        if not subtitle_tracks:
            return None, f"File not found or no {language} subtitle tracks inside\n" + output
        output_file = output_basename or media_file.rsplit('.', 1)[0]
        codec = subtitle_tracks[0][1]
        if codec and "ass" in codec:
            output_file += ".ass"
        elif codec and ("srt" in codec or "subrip" in codec or "mov_text" in codec):
            output_file += ".srt"
        else:
            return None, f"Unknown subtitles codec ({codec}) for {language}\n" + output
        if dry_run:
            return output_file, output
        extract_command = ["ffmpeg", "-i", media_file, "-map", subtitle_tracks[0][0], output_file]
        extract_result = subprocess.run(extract_command, capture_output=True, text=True)
        output += '\n' + extract_result.stdout + '\n' + extract_result.stderr
        if extract_result.returncode != 0:
            return None, output
        if convert_to_srt and output_file.endswith(".ass"):
            output_file = assToSrt(output_file)
        return output_file, output + "\n"
    except FileNotFoundError:
        return None, "ffmpeg is not installed"

def _ass_time_to_srt_time(ass_time):
    time_parts = ass_time.split(":")
    hours = int(time_parts[0])
    minutes = int(time_parts[1])
    seconds, centiseconds = map(int, time_parts[2].split("."))
    milliseconds = centiseconds * 10
    srt_time = f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"
    return srt_time

def assToSrt(ass_file_path:str) -> str:
    with open(ass_file_path, 'r', encoding='utf-8') as ass_file:
        lines = ass_file.readlines()
    events = []
    for line in lines:
        if line.startswith("Dialogue:"):
            parts = line.split(",", 9)
            start_time = parts[1].strip()
            end_time = parts[2].strip()
            text = parts[9].strip().replace(r'\N', '\n').replace(r'\n', '\n')
            start_time_srt = _ass_time_to_srt_time(start_time)
            end_time_srt = _ass_time_to_srt_time(end_time)
            events.append((start_time_srt, end_time_srt, text))
    srt_file_path = ass_file_path.rsplit('.', 1)[0] + ".srt"
    with open(srt_file_path, 'w', encoding='utf-8') as srt_file:
        for i, event in enumerate(events, start=1):
            start_time, end_time, text = event
            srt_file.write(f"{i}\n")
            srt_file.write(f"{start_time} --> {end_time}\n")
            srt_file.write(f"{text}\n\n")
    return srt_file_path

def _fileTreeNodes(startPath:str, file_extensions:list, backup_file_extensions:list, exclude_suffixes:list) -> list|None:
    nodes = None
    dir = sorted(os.scandir(startPath), key=lambda x: x.name)
    for item in dir:
        name = item.name.lower()
        path = item.path
        for exclude_suffix in exclude_suffixes:
            if name.endswith(exclude_suffix):
                item = None
                continue
        if item == None:
            continue
        if item.is_dir():
            children = _fileTreeNodes(path, file_extensions, backup_file_extensions, exclude_suffixes)
            if (children != None):
                if (nodes == None):
                    nodes = []
                nodes.append({"label":name + " /", "value":path, "children": children})
        elif item.is_file():
            for i in range(len(file_extensions)):
                if name.endswith(backup_file_extensions[i]):
                    ext = backup_file_extensions[i]
                elif name.endswith(file_extensions[i]):
                    ext = file_extensions[i]
                else:
                    continue
                pos = name.rfind(ext)
                srtFile = name[:pos]
                if (nodes == None):
                    nodes = []
                for srtEntry in nodes:
                    if srtEntry["label"] == srtFile:
                        break
                else:
                    nodes.append({"label":srtFile, "value":path[:pos + len(path) - len(name)] + ext})
    return nodes

def fileTree(startPath:str, file_extensions:list, backup_extension:str|None=None, exclude_suffixes:list=[]) -> list:
    DEBUG_NODES = False

    backup_file_extensions = file_extensions if backup_extension == None else [x + backup_extension for x in file_extensions]
    if DEBUG_NODES:
        print("Backup file extensions:")
        pprint.pprint(backup_file_extensions)
    lastSlash = startPath.rfind("/")
    if lastSlash == -1:
        lastSlash = startPath.rfind("\\")
    nodes = [{"label": startPath[lastSlash + 1:] + " /", "value": startPath,
             "children": _fileTreeNodes(startPath, file_extensions, backup_file_extensions, exclude_suffixes)}]
    if DEBUG_NODES:
        if (nodes != None):
            print("Nodes for " + startPath)
            pprint.pprint(nodes)
    return nodes

