# TranslatePi


TranslatePi is a versatile translation tool designed to handle various document types, including **subtitles**, **HTML pages**, and **epub/mobi ebooks**. It offers both a command-line interface (CLI) for direct translation using any of the supported providers and a robust web-based client/server architecture for orchestrating arbitrarily complex or time-consuming translation jobs. The name "TranslatePi" reflects the application design for efficient deployment on low-resources always-on Linux servers, such as a Raspberry Pi. Its architecture enables a lightweight local footprint while harnessing powerful remote translation capabilities provided by external AI services.

PDF translation is experimental. See the [implementation plan and prototype findings](experiments/pdf/PLAN.md) for current progress and remaining work.

## Table of Contents
- [Installation and Setup](#installation-and-setup)
- [Translation Providers](#translation-providers)
- [CLI Usage](#cli-usage)
- [Server Configuration](#server-configuration)
- [Usage from within Python](#usage-from-within-python)

## Installation and Setup

### Prerequisites
- Python 3.11 or higher.

### Steps
1.  **Clone the Repository**:
    ```bash
    git clone https://github.com/gioannid/translatepi.git
    cd translatepi
    ```

2.  **Install Core Dependencies**:
    For typical usage (CLI, basic server), install the main dependencies:
    ```bash
    pip install -r requirements.txt
    ```

3.  **Install WSGI Server Dependencies (Optional)**:
    If you plan to run the server using the proposed `gunicorn` WSGI server (only supported under Linux), install these additional dependencies:
    ```bash
    pip install -r server/requirements-wsgi.txt
    ```


## Translation Providers

*   **`Uppercase`**:
    A simple dummy translator primarily used for testing and demonstration purposes. It converts all input text to uppercase and applies a small, simulated delay. It does not connect to any external service.
    *   **Use Case**: Internal testing, placeholder, and understanding translator mechanics without external dependencies.

*   **`StdIO`**:
    An interactive translator that reads translation directly from standard input (console). This allows for manual, human-driven translation, making it suitable for situations where a user wants to provide translations in real-time or for debugging translation logic. Available only via CLI.
    *   **Use Case**: Manual translation, debugging, interactive workflows.

*   **`OpenAI`**:
    Integrates with OpenAI's (or compatible) chat completion API, making possible to utilize any powerful Large Language Models (LLM) like GPT-5. This translator is designed for real-time, arbitrarily high-quality translations depending on the LLM used. It supports multiple API keys for redundancy and rate limit management. Default OpenAI API endpoint can be overriden, therefore this provider can be used also with a locally running LLM accessible via OpenAI-compatible API (e.g. `llama-server`).
    *   **Use Case**: High-quality, general-purpose translation leveraging advanced LLM capabilities. Access to locally running LLMs.

*   **`OpenAIBatch`**:
    Leverages OpenAI's Batch API for cost-efficient, asynchronous processing of potentially large translation volumes. This is ideal for translating entire books or extensive document collections, as it's optimized for throughput rather than immediate response. It manages input and output files on the OpenAI platform.
    *   **Use Case**: Translating large datasets, ebooks, or long documents where immediate response is not critical, benefiting from potential cost efficiencies and higher rate limits of batch processing.

*   **`Gemini`**:
    Special flavor of `OpenAI` which utilizes Google's Gemini LLMs family through its OpenAI-compatible API without the need to manually input the Gemini API endpoint. At the time of writing these lines and contrary to OpenAI, Google is offerring quite generous free quota to its LLMs (but you will still need an API key from [Google AI Studio](https://aistudio.google.com/app/apikey)).
    *   **Use Case**: Similar to `OpenAI`. Free tier available.

*   **`Gpt4Free`**:
    Utilizes the `g4f` library, providing unofficial, free access via web GUI scraping to various LLM providers (e.g., OpenAI, Gemini, Claude) that typically require API keys. This translator attempts to bypass official rate limits and offers provider rotation for resilience. Due to its unofficial nature, reliability can vary significantly and therefore **this provider is not recommended for production use**. 
    *   **Use Case**: Experimental, budget-conscious translation where reliability and official support are not critical. Accessing different LLMs without direct API access.

*   **`Google`**:
    Connects to the free Google Translate web service for real-time translation. It operates without requiring API keys and is generally suitable for quick, general-purpose translations when high translation quality is not critical. Reliability is good for standard use but may encounter rate limits or connection issues with very high volumes.
    *   **Use Case**: Quick, ad-hoc, or moderate volume translation tasks where the quality of Google Translate's web service is sufficient.

### Translators Comparison

| Translator    | Quality          | Reliability      | Speed          | Price                       | Document Format Preservation |
| :------------ | :--------------- | :--------------- | :------------- | :-------------------------- | :--------------------------- |
| `Uppercase`   | None (dummy)     | Excellent           | Very High      | Free                        | Excellent            |
| `StdIO`       | Varies (human provided)| CLI only   | Very Low       | Free                        | Varies (human provided)      |
| `OpenAI`      | High - SotA (LLM)| Very High        | High           | Paid (OpenAI API key needed)| High                         |
| `OpenAIBatch` | High - SotA (LLM)| High (async)     | Low (batch)    | Paid (OpenAI API key needed, cost-efficient bulk)| High                         |
| `Gemini`      | High - SotA (LLM)| Medium - High    | High           | Free / Paid (Gemini API key needed)| High                         |
| `Gpt4Free`    | Varies           | Low              | Low - Medium   | Free (unofficial)          | Varies                       |
| `Google`      | Medium (non AI powered)| High           | High          | Free (web service)         | Medium                          |


## CLI Usage

The `translate-cli.py` script provides a powerful command-line interface for directly translating documents, using any of the supported translator providers, without the need to bring up the application server.

### Basic Command Structure

```bash
python src/translate-cli.py <input_file> <translator_name> <target_language> [options]
```

### Arguments

*   `<input_file>`: Path to the input file (`.srt`, `.epub`, `.mobi`, `.html` or `.htm`).
*   `<translator_name>`: The translation provider to use (refer to [Translation Providers](#translation-providers) for all available options).
*   `<target_language>`: The language to translate into (e.g. `Greek`).

### Options

*   `-s --source-lang <language>`: Source language. If not specified, the translation provider will attempt to auto-detect it.
*   `-c --config <key=value>`: Configuration for the translator, in `key=value` format. Can be specified multiple times (e.g., `-c model=gpt-4o -c api_key=["YOUR_KEY"]`).
*   `-o --output-file <path>`: Path to the output file. If not specified, the input file will be overwritten (with a `.en.` suffix for the original).
*   `--scope <start_index> <end_index>`: Limit the translation scope within two indices (-1 for unbounded).
*   `--restart`: Ignore any existing partial translation and start from scratch.
*   `--log-file <path>`: Path to a file for detailed logging.
*   `--debug`: Enable debug output to the console.
*   `--verbose`: Enable verbose debug output to the console.
*   `--dry-run`: Dry run, do not persist any changes.

### Examples

Translate an SRT file using Google Translator to Spanish:
```bash
python src/translate-cli.py my_movie.srt Google Spanish
```

Translate an English HTML file to Greek using OpenAI (GPT-4o), specifying also an API key:
```bash
python src/translate-cli.py my_page.html OpenAI Greek -s English -c model=gpt-4o -c api_key=["YOUR_OPENAI_API_KEY"] --log-file translation.log
```


## Server Configuration

TranslatePi can run as a server to manage translation jobs and services submitted via a REST API.

### Running the Server Directly (Windows/Linux)

```bash
cd src/server
python translate_server.py
```
By default, the Flask server will run on `http://127.0.0.1:19999`. You can configure the port and other settings (such as any API keys) in `server/translate_pi_server_config.py`.

### Running with Gunicorn (Linux/macOS)

For production deployments, it's recommended to use a WSGI server like Gunicorn.
First, ensure you have installed the WSGI server dependencies: `pip install -r server/requirements-wsgi.txt`.

Then, use the provided script:
```bash
bash server/start-wsgi.sh
```
This script will start `gunicorn` on port 19999, using some reasonable values for rest parameters of the server (worker threads, logging).

### Starting the Client

The `translate_client.py` script provides a Streamlit-based web interface, reachable by default at port 8501, for interacting with the TranslatePi server. It allows users to:
*   View and manage multiple instances of translation providers.
*   Submit new translation jobs.
*   Monitor running jobs.
*   Review completed and pending translations.
*   Manually fix translations in an interactive editor.

```bash
cd src/client
streamlit run translate_client.py <job_class> <search_path1> [search_path2 ...] [upload=/path/to] [endpoint_url] [testing]
```

#### Arguments

*   `<job_class>`: The type of content the client will manage (`subtitles`, `ebook`, or `html`).
*   `<search_path1> [search_path2 ...]`: One or more directories where the client will look for files to translate.
*   `upload=/path/to` (Optional): A (sub-)directory under `search_path`s where the user can upload local files via the web interface.
*   `endpoint_url` (Optional): The URL of the TranslatePi server (default is `http://127.0.0.1:19999`).
*   `testing` (Optional): Enable testing mode, which provides debug output to the console.

#### Example

Start the client to manage subtitle translations, searching in the `data/subtitles` directory:
```bash
streamlit run translate_client.py subtitles data/subtitles
```

Start the client for HTML files, searching in `data/html`, allowing uploads to `data/html/uploads`, and connecting to a specific TranslatePi server:
```bash
streamlit run translate_client.py --server.port 20002 html data/html upload=data/html/uploads http://my-translateserver.com:19999
```

This will launch a web application in your browser at `http://localhost:20002`.


### TranslatePi API Overview

This chapter provides an overview of the REST API endpoints for the TranslatePi server, defined in `src/server/api.py`. There are various endpoints to manipulate and query `Service`s (instances of translation providers hereby called *translator classes*) and `Job`'s (translation jobs submitted to the server to be eventually handled by one or more `Service`s, identifiable by their *path to file* and belonging to a *job class* like *subtitles* or *epub*), along with helper debugging endpoints.

---

#### `ROOT`
- **Path**: `/`
- **Methods**: `GET`, `POST`
  - `GET /`
    - **Description**: Returns the server's debug status, notification activity, and a summary of all pending jobs and active services.
    - **Response**:
      ```json
      {
        "debug": bool,
        "id": str,
        "notifications_active": str | None,
        "pending": list[Job],
        "services": list[Service]
      }
      ```
  - `POST /`
    - **Description**: Submits a new translation job to the server.
    - **Request Body**:
      ```json
      {
        "id": str (path to job file),
        "class": "subtitles" | "html" | "ebook" | "test" | "unittest",
        "retain_content": bool (optional, default: false),
        "services": list[str] (optional, default: all available services),
        "max_services": int (optional, default: 1),
        "source_language": str (optional, default: as configured),
        "target_language": str (optional, default: as configured),
        "content": str (optional, for "test" jobs)
      }
      ```
    - **Response**: `str` message indicating success or failure (`200 OK`, `400 Bad Request`, `409 Conflict`).

---

#### `DEBUG`
- **Path**: `/debug`
- **Methods**: `GET`
  - `GET /debug`
    - **Description**: Initiates a stream of combined debug information from all active services.
    - **Response**: `text/plain` stream of debug logs.

---

#### `SCRIPT`
- **Path**: `/script/<path:service_id>`
- **Methods**: `GET`
  - `GET /script/<path:service_id>`
    - **Description**: Initiates a stream of the bot script output produced by a specific service for its current job.
    - **Response**: `text/plain` stream of bot script. (`404 Not Found` if service does not exist).

---

#### `CONTENT`
- **Paths**: `/content/<string:job_class>/<path:job_id>`, `/content/<path:service_id>`
- **Methods**: `GET`
  - `GET /content/<string:job_class>/<path:job_id>`
    - **Description**: Retrieves the translated content for a specific completed job. The job must have been submitted with `retain_content=True`.
    - **Response**: `application/json` containing the content (e.g., pandas DataFrame serialized to JSON split format). (`404 Not Found` if job not found).
    ```json
    {
      "columns": list[str,
      "data": list[list[str]],
      "index": list[int]
    }
    ```
  - `GET /content/<path:service_id>`
    - **Description**: Initiates a stream of the translated content produced by a specific service for its current job.
    - **Response**: `application/json` stream of content updates. (`404 Not Found` if service does not exist).

---

#### `RUNNING`
- **Paths**: `/running/<string:job_class>/<path:job_id>`, `/running/<path:service_id>`, `/running`
- **Methods**: `GET`, `DELETE`
  - `GET /running/<string:job_class>/<path:job_id>`
    - **Description**: Retrieves detailed information about a specific running job.
    - **Response**: `Job` object. (`404 Not Found` if job not found).
  - `DELETE /running/<string:job_class>/<path:job_id>`
    - **Description**: Requests a specific running job to stop.
    - **Response**: `str` message (`202 Accepted`). (`404 Not Found` if job not found).
  - `GET /running/<path:service_id>`
    - **Description**: Retrieves detailed information about the job currently running on a specific service.
    - **Response**: `Job` object. (`404 Not Found` if service does not exist).
  - `DELETE /running/<path:service_id>`
    - **Description**: Requests the job running on a specific service to stop.
    - **Response**: `str` message (`202 Accepted`). (`404 Not Found` if service does not exist or no job running).
  - `GET /running`
    - **Description**: Lists detailed information for all currently running jobs across all services.
    - **Response**: `list[Job]`.

---

#### `SERVICES`
- **Paths**: `/services/<path:service_id>`, `/services`
- **Methods**: `GET`, `POST`, `DELETE`
  - `GET /services/<path:service_id>`
    - **Description**: Retrieves detailed information for a specific service.
    - **Response**: `Service` object. (`404 Not Found` if service does not exist).
  - `DELETE /services/<path:service_id>`
    - **Description**: Requests a specific service to stop and be deleted.
    - **Response**: `str` message (`202 Accepted`). (`404 Not Found` if service does not exist).
  - `GET /services`
    - **Description**: Lists summary information for all configured services.
    - **Response**: `list[Service]`.
  - `POST /services`
    - **Description**: Creates a new service or reconfigures an existing one.
    - **Request Body**:
      ```json
      {
        "id": str (service identifier),
        "class": str (translator class, e.g., "OpenAITranslator"),
        "status": "Running" | "Not started" (optional, default: "Running"),
        "test": bool (optional, default: true, runs a test job),
        "cookies": list[dict] (optional),
        "username": str (optional),
        "password": str (optional),
        "proxies_url": str (optional, proxies to use while querying the provider)
        // ... other translator-specific fields
      }
      ```
    - **Response**: `str` message (`200 OK`, `202 Accepted`, `400 Bad Request`).

---

#### `DONE`
- **Path**: `/done/<string:job_class>`
- **Methods**: `GET`, `DELETE`
  - `GET /done/<string:job_class>`
    - **Description**: Lists detailed information for all completed jobs of a specified class.
    - **Response**: `list[Job]`.
  - `DELETE /done/<string:job_class>`
    - **Description**: Purges all completed jobs of a specified class from the server's record.
    - **Response**: `str` message indicating the number of purged jobs (`200 OK`).

---

#### `PENDING`
- **Paths**: `/pending/<string:job_class>/<path:job_id>`, `/pending/<string:job_class>`
- **Methods**: `GET`, `DELETE`, `PUT`
  - `GET /pending/<string:job_class>/<path:job_id>`
    - **Description**: Retrieves detailed information about a specific pending job still in queue (not yet undertaken by any service).
    - **Response**: `Job` object. (`404 Not Found` if job not found).
  - `DELETE /pending/<string:job_class>/<path:job_id>`
    - **Description**: Removes a specific pending job from the queue.
    - **Response**: `str` message (`200 OK`). (`404 Not Found` if job not found).
  - `PUT /pending/<string:job_class>/<path:job_id>`
    - **Description**: Moves a specific pending job in the queue to be processed before another specified job.
    - **Request Body**:
      ```json
      {
        "id": str,
        "class": str
      }
      ```
      (The `id` and `class` of the job that the current job will be prioritized over).
    - **Response**: `str` message (`200 OK`). (`400 Bad Request` if body missing, `404 Not Found` if job not found).
  - `GET /pending/<string:job_class>`
    - **Description**: Lists summary information for all pending jobs of a specified class.
    - **Response**: `list[Job]`.


## Usage from within Python

TranslatePi's core translation logic can be integrated into other Python scripts. The `translate-cli.py` script itself serves as a good example of how to invoke the translation process.

Here's a simplified example demonstrating how to translate a file programmatically:

```python
import asyncio
import translators
import translation_content
from pathlib import Path
import logging

# Configure basic logging for the example
logging.basicConfig(level=logging.DEBUG, format='[%(name)s] %(levelname)s: %(message)s')
LOGGER = logging.getLogger("translate_api_example")
translation_content.initLogger(LOGGER, debug_console=True)

async def translate_document(input_file_path: Path, target_lang: str, translator_name: str, source_lang: str = None, **translator_params):
    """
    Translates a document using the specified translator and saves the output.
    """
    LOGGER.info(f"Starting translation for {input_file_path} to {target_lang} using {translator_name}")

    # Determine content handler based on file extension
    suffix = input_file_path.suffix.lower()
    
    if suffix == ".srt":
        ContentHandler = translation_content.Subtitles
    elif suffix in [".html", ".htm"]:
        ContentHandler = translation_content.HtmlPage
    elif suffix in [".epub", ".mobi"]:
        ContentHandler = translation_content.Ebook
    else:
        LOGGER.error(f"Unsupported file type: {suffix}")
        return

    content = ContentHandler(str(input_file_path))

    # Read the content of the input file
    content.read(str(input_file_path))

    # Get the translator class dynamically
    try:
        TranslatorClass = getattr(translators, translator_name)
    except AttributeError:
        # Try appending "Translator" suffix if not found directly
        try:
            TranslatorClass = getattr(translators, translator_name + "Translator")
        except AttributeError:
            LOGGER.error(f"Translator '{translator_name}' not found.")
            return

    # Instantiate and run the translator
    translator = TranslatorClass(
        source_language=source_lang,
        target_language=target_lang,
        content=content,
        **translator_params
    )

    await translator.start()
    LOGGER.info(f"Translation complete. Output file: {content.output_file}")
    
    # Clean up translator resources
    translator.close()

if __name__ == "__main__":
    # Example usage: Translate an SRT file using GoogleTranslator
    # For GoogleTranslator, no special API key is needed for basic usage.
    # For OpenAI, you would pass api_key=["YOUR_OPENAI_API_KEY"] in translator_params.
    
    # Create a dummy example.srt for testing if it doesn't exist
    dummy_srt_path = Path("example.srt")
    if not dummy_srt_path.exists():
        with open(dummy_srt_path, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:02,000\nHello world!\n\n")
            f.write("2\n00:00:03,000 --> 00:00:05,000\nThis is a test subtitle.\n")
        LOGGER.info(f"Created dummy file: {dummy_srt_path}")

    asyncio.run(translate_document(
        input_file_path=dummy_srt_path,
        target_lang="Spanish",
        translator_name="Google", # Use "Google", "OpenAI", etc.
        source_lang="English" # Optional, translator can often auto-detect
        # api_key=["YOUR_API_KEY_HERE"] # Example for API-based translators
    ))

```