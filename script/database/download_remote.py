#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

print(
    "This script only work with localhost:8069, not working with remote instance."
)

import logging
import os
import sys
import tempfile
from pathlib import Path

import requests

ODOO_URL = ""  # Your Odoo server URL
DATABASE_NAME = ""
MASTER_PASSWORD = ""
# BACKUP_FORMAT = env('BACKUP_FORMAT', default='zip')  # 'zip' or 'dump'
BACKUP_FORMAT = "zip"  # 'zip' or 'dump'
OUTPUT_FILE_NAME = f"{DATABASE_NAME}_backup.{BACKUP_FORMAT}"

# --- Logger Setup ---
logger = logging.getLogger(__name__)

# TODO not working with remote, only localhost
logger.error(
    "This script is not working with remote instance, only http://127.0.0.1:8069"
)


# --- Function to download the database ---
def download_odoo_db():
    logger.info(
        f"Attempting to download database '{DATABASE_NAME}' from URL '{ODOO_URL}'..."
    )

    # URL for the backup endpoint
    backup_url = f"{ODOO_URL}/web/database/backup"

    # Form data for the POST request
    payload = {
        "master_pwd": MASTER_PASSWORD,
        "name": DATABASE_NAME,
        "backup_format": BACKUP_FORMAT,
    }

    try:
        # Execute the POST request to start the backup
        response = requests.post(backup_url, data=payload, stream=True)
        response.raise_for_status()  # Raise an exception for bad status codes

        # --- VALIDATION ---
        content_type = response.headers.get("Content-Type", "").split(";")[0]

        # Check if the content type is valid
        expected_types = ["application/zip", "application/octet-stream"]
        if content_type not in expected_types:
            logger.error(
                f"ERROR: Expected one of {expected_types} but got {content_type}."
            )
            logger.error(
                "This usually indicates a server-side error or an incorrect master password."
            )
            sys.exit(1)

        # ONE iterator reads the whole body. An abandoned iter_content
        # generator closes the connection of a chunked response when it is
        # collected, and a second one would then end early: the archive
        # written after it would be truncated yet look complete.
        flux = response.iter_content(chunk_size=8192)
        # Check if the content is an HTML page (to handle incorrect passwords)
        first_chunk = next(flux, b"")
        if not first_chunk:
            logger.error(
                "ERROR: The server returned an empty response instead of a database file."
            )
            sys.exit(1)
        if first_chunk.startswith(b"<"):
            logger.error(
                "ERROR: It seems the server returned an HTML page instead of a database file."
            )
            logger.error(
                "This is often due to an incorrect master password or an invalid request."
            )
            logger.error("Server Response (First 200 chars):")
            page = first_chunk
            for chunk in flux:
                if len(page) >= 200:
                    break
                page += chunk
            logger.error(page[:200].decode("utf-8", errors="replace"))
            sys.exit(1)

        # --- DOWNLOAD ---
        logger.info(f"Download started, saving to '{OUTPUT_FILE_NAME}'...")

        output_path = Path(OUTPUT_FILE_NAME)
        # The body goes to a temporary file beside the destination, renamed
        # only once the stream ends without error: a transfer cut by the
        # server raises, and leaves neither a truncated archive under the
        # final name nor a leftover, and a file already there stays intact.
        descripteur, provisoire = tempfile.mkstemp(
            prefix=f"{output_path.name}.part.", dir=output_path.parent
        )
        try:
            with os.fdopen(descripteur, "wb") as f:
                # Write the content from the first chunk to the file
                f.write(first_chunk)
                # Continue writing the rest of the SAME stream
                for chunk in flux:
                    f.write(chunk)
            # mkstemp creates its file 0600: the backup gets the mode the
            # umask gives any new file, as open() did.
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(provisoire, 0o666 & ~umask)
            os.replace(provisoire, output_path)
        except BaseException:
            Path(provisoire).unlink(missing_ok=True)
            raise

        logger.info(
            f"Download successful! File saved at: {output_path.resolve()}"
        )

    except requests.exceptions.RequestException as e:
        logger.error(
            f"An error occurred while connecting to the Odoo server: {e}"
        )
    except Exception as e:
        logger.error(f"An unexpected error occurred: {e}")


# --- Script execution ---
if __name__ == "__main__":
    # La journalisation se règle ici et non à l'import : un module qui
    # l'importe garde la sienne.
    logging.basicConfig(level=logging.INFO)
    # The variables ship empty: an unset URL or database name stops the
    # script before any request.
    if not ODOO_URL or not DATABASE_NAME:
        logger.error(
            "Please configure the ODOO_URL, DATABASE_NAME, and MASTER_PASSWORD variables at the start of the script."
        )
        sys.exit(1)

    download_odoo_db()
