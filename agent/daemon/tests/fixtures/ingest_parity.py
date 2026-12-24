"""The Python side of `tests/ingest_parity.rs`. Temporary directories only.

    discover ROOT RULES_JSON     what `ignore.discover` finds, as JSON
    library DATA_DIR             a library with an interrupted managed import
    recover DATA_DIR             `importer.recover_managed`
"""

import json
import sys
from pathlib import Path

from docket.core.db.models import VersionStatus


def main() -> None:
    command, first = sys.argv[1], Path(sys.argv[2])
    if command == "discover":
        from docket.documents.ingestion.ignore import discover
        from docket.documents.ingestion.pipeline import DISCOVERABLE_EXTENSIONS

        report = discover(first, extensions=DISCOVERABLE_EXTENSIONS, extra_rules=sys.argv[3], track_skips=True)
        relative = lambda paths: [p.relative_to(first).as_posix() for p in paths]
        print(json.dumps({
            "files": relative(report.files), "dirs_skipped": report.dirs_skipped,
            "files_skipped": report.files_skipped, "invalid": relative(report.invalid),
            "invalid_skipped": report.invalid_skipped, "unsupported": sorted(relative(report.unsupported)),
            "unsupported_other": report.unsupported_other,
        }))
        return
    from docket.documents.ingestion import importer

    from docket.interfaces.cli.context import build_context

    app = build_context()  # DOCKET_DATA_DIR names the library
    if command == "library":
        folder = first / importer.MANAGED_DIRNAME
        folder.mkdir(parents=True)
        source = app.source_manager.register_source(folder, display_name=importer.MANAGED_DISPLAY_NAME)
        for name, status in (("done.txt", VersionStatus.READY), ("cut.txt", VersionStatus.PENDING),
                             ("also cut.txt", VersionStatus.PENDING)):
            path = folder / name
            path.write_text(name)
            version = app.evidence_manager.ingest_file(source.id, path, parser_name="p", parser_version="1")
            if status != VersionStatus.PENDING:
                app.evidence_manager.mark_version_status(version.id, status)
        (folder / ".import-1-1.tmp").write_text("half")
    else:
        print(json.dumps(importer.recover_managed(app)))


if __name__ == "__main__":
    main()
