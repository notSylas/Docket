"""Apply the established controller regressions to C9's actual runtime.

The former blanket ingest/watch/UI refusal case is updated for C9's deliberately
exposed ingest command. Actual missing-asset refusal is checked separately.
"""
import importlib.util
from pathlib import Path
import unittest
from unittest import mock

here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('c7_controller_regressions',here.parent/'tests/test_packaging.py')
legacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(legacy)
spec=importlib.util.spec_from_file_location('actual_c9_runtime',here/'runtime.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
legacy.r=runtime


class C9ControllerRegressions(legacy.PackagingTests):
    def test_unvalidated_parser_commands_rejected_before_library_write(self):
        fake={'files':{},'runtime_packages':{}}
        with mock.patch.object(runtime,'manifest',return_value=fake),mock.patch.object(runtime,'verify_environment',return_value={}),mock.patch.object(runtime,'check_library') as library:
            for command in ['watch','ui']:
                with self.assertRaisesRegex(runtime.PreviewError,'Other commands require separate review'):
                    runtime.main(['cli','--',command])
            library.assert_not_called()


if __name__=='__main__':unittest.main()
