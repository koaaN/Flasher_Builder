import contextlib
import io
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile
from types import SimpleNamespace

from flasher_builder.backend import BuildError, Cancelled, Catalog, ROOT, Worker, build, clean_source, validate_ota, normalize_assets
from flasher_builder.device_layout import image_folder, template_subtree
from flasher_builder.runtime import Runtime
from flasher_builder.selftest import make_ota


class BuilderTests(unittest.TestCase):
    def test_cancelled_build_removes_only_its_own_job(self):
        for phase in ('prepare', 'extract', 'package', 'folder'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); output = root/'output'; output.mkdir()
                previous = output/'completed'; previous.mkdir()
                (previous/'package.zip').write_bytes(b'completed package')
                source = root/'original.zip'; source.write_bytes(b'original OTA')
                cancel = root/'cancel'
                args = SimpleNamespace(repo=str(ROOT), output=str(output), device='Oneplus 13',
                    kind='SuperHybrid Flasher', region='GLO', base='', ota=str(source),
                    bloat_dir=str(root/'bloat'), cancel=str(cancel), fixture=True, no_zip=phase == 'folder')
                replace = Path.replace
                def finalize(path, destination):
                    result = replace(path, destination)
                    cancel.touch()
                    return result
                def stop(worker, destination):
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(b'incomplete build data')
                    cancel.touch(); worker.check()
                def prepare(worker, args, role, destination):
                    if phase == 'prepare': stop(worker, destination)
                    destination.write_bytes(b'copied OTA')
                    return '1.2.3.4', 32, {}
                def normalize(repo, assets, dev, template): assets.mkdir()
                def stage(worker, assets, destination, *args):
                    destination.mkdir(); return destination
                def images(worker, assets, result, *args):
                    if phase == 'extract': stop(worker, result/'partial.img')
                    boot = result/'OOS_FILES_HERE'; boot.mkdir()
                    (boot/'boot.img').write_bytes(b'boot'); (result/'super.img').write_bytes(b'super')
                    return result
                with patch('flasher_builder.backend.check_environment'), \
                     patch('flasher_builder.backend.require_local_bloat'), \
                     patch('flasher_builder.backend.prepare_ota', side_effect=prepare), \
                     patch('flasher_builder.backend.normalize_assets', side_effect=normalize), \
                     patch('flasher_builder.native_pipeline.stage', side_effect=stage), \
                     patch('flasher_builder.native_pipeline.build_images', side_effect=images), \
                     patch('flasher_builder.backend.package', side_effect=lambda worker, result, dest: stop(worker, dest)), \
                     patch.object(Path, 'replace', finalize if phase == 'folder' else replace), \
                     contextlib.redirect_stdout(io.StringIO()) as log:
                    with self.assertRaises(Cancelled): build(args)
                self.assertEqual(list(output.iterdir()), [previous])
                self.assertEqual((previous/'package.zip').read_bytes(), b'completed package')
                self.assertEqual(source.read_bytes(), b'original OTA')
                self.assertIn('Cancelled build output removed.', log.getvalue())

    def test_every_workflow_combination_has_assets(self):
        catalog = Catalog()
        self.assertEqual(len(catalog.builders), 96)
        for (kind, dev, region), builder in catalog.builders.items():
            device = next(k for k, v in catalog.devices.items() if v == dev)
            with self.subTest(device=device, kind=kind, region=region):
                catalog.selection(device, kind, region)
                self.assertTrue((ROOT / 'build_scripts' / builder).is_file())
                if 'Super' in kind:
                    self.assertGreater(catalog.sizes[dev], 0)
        with self.assertRaises(BuildError):
            catalog.selection('Oneplus 13', 'SuperHybrid Flasher', 'INVALID')

    def test_oneplus12_registration_and_oos_template(self):
        catalog = Catalog()
        self.assertEqual(catalog.devices['Oneplus 12'], '12')
        self.assertEqual(catalog.types('Oneplus 12'), ['SuperHybrid Flasher', 'RegionalHybrid Flasher'])
        self.assertEqual(catalog.regions('Oneplus 12', 'SuperHybrid Flasher'),
                         ['GLO', 'EU', 'IN', 'NA', 'CN'])
        self.assertEqual(catalog.selection('Oneplus 12', 'SuperHybrid Flasher', 'CN')[1],
                         'BUILD_SUPER.sh')
        self.assertEqual(catalog.region_sizes['12'], (17179869184, 17179869184))
        template = ROOT / 'flasher_scripts/12/oos/super'
        for relative in ('Super_Flasher.bat', 'Super_Flasher.sh',
                         'META-INF/com/google/android/update-binary',
                         'META-INF/com/google/android/updater-script',
                         'META-INF/com/google/android/helpers/pack_super',
                         'META-INF/com/google/android/helpers/unpack_super',
                         'META-INF/com/google/android/helpers/volprompt'):
            self.assertTrue((template / relative).is_file(), relative)
        bat = (template / 'Super_Flasher.bat').read_text(encoding='utf-8')
        self.assertIn('Oneplus 12 - OOS Super Flasher', bat)
        self.assertNotIn('OP13', bat)
        for region in ('GLO', 'EU', 'IN', 'NA', 'CN'):
            self.assertEqual(catalog.super_size('12', region), 17179869184)

    def test_oneplus12_cos_linux_script_keeps_op12_baseline(self):
        template = ROOT / 'flasher_scripts/12/cos/super'
        linux = template / 'Super_Flasher_COS.sh'
        self.assertTrue(linux.is_file())
        content = linux.read_text(encoding='utf-8')
        self.assertIn('#!/usr/bin/env bash', content)
        self.assertIn('Oneplus 12 - COS Super Flasher', content)
        self.assertIn('"$FASTBOOT" flash super super.img', content)
        self.assertIn('"$FASTBOOT" flash my_preload_a OOS_FILES_HERE/my_preload.img', content)
        self.assertIn('"$FASTBOOT" --set-active=a', content)
        self.assertIn('super.img not found. This SuperHybrid package is incomplete; nothing was flashed.', content)
        self.assertNotIn('PARTITIONS', content)
        self.assertNotIn('system_dlkm_oki', content)

    def test_oneplus12_cos_super_template_uses_only_op12_images(self):
        template = ROOT / 'flasher_scripts/12/cos/super'
        for relative in ('Super_Flasher_COS.bat', 'Super_Flasher_COS.sh',
                         'META-INF/com/google/android/update-binary',
                         'META-INF/com/google/android/updater-script',
                         'META-INF/com/google/android/helpers/pack_super_regional',
                         'META-INF/com/google/android/helpers/unpack_super',
                         'META-INF/com/google/android/helpers/volprompt'):
            self.assertTrue((template / relative).is_file(), relative)
        bat = (template / 'Super_Flasher_COS.bat').read_text(encoding='utf-8')
        self.assertIn('Oneplus 12 - COS Super Flasher', bat)
        self.assertIn('%fastboot% flash super super.img', bat)
        self.assertIn('%fastboot% flash my_preload_a OOS_FILES_HERE\\my_preload.img', bat)
        self.assertIn('super.img not found. This SuperHybrid package is incomplete; nothing was flashed.', bat)
        self.assertNotIn('set "partitions=', bat)
        self.assertNotIn('system_dlkm_oki', bat)
        updater = (template / 'META-INF/com/google/android/updater-script').read_text(encoding='utf-8')
        refs = set(re.findall(r'package_extract_file\("COS_FILES_HERE/([^"/]+)"', updater))
        self.assertEqual(len(refs), 32)
        for name in ('pdp.img', 'pdp_cdb.img', 'pvmfw.img',
                     'soccp_dcd.img', 'soccp_debug.img', 'spuservice.img'):
            self.assertNotIn(name, refs)
        for name in ('abl.img', 'boot.img', 'dtbo.img', 'init_boot.img',
                     'oplusstanvbk.img', 'vendor_boot.img', 'vbmeta.img',
                     'xbl.img'):
            self.assertIn(name, refs)
        for name in ('my_bigball.img', 'my_carrier.img', 'my_company.img',
                     'my_engineering.img', 'my_heytap.img', 'my_manifest.img',
                     'my_preload.img', 'my_product.img', 'my_region.img',
                     'my_stock.img', 'odm.img', 'product.img', 'system.img',
                     'system_dlkm.img', 'system_ext.img', 'vendor.img',
                     'vendor_dlkm.img'):
            self.assertNotIn(name, refs)
        self.assertIn('package_extract_file("super.img", "/sdcard/super.img")', updater)
        self.assertIn('helpers/pack_super_regional', updater)
        self.assertIn('package_extract_file("OOS_FILES_HERE/my_preload.img"', updater)
        self.assertNotIn('system_dlkm_oki', updater)

    def test_android17_ota_metadata_selects_cos_variant(self):
        cn = dict(android_version='17', version_name='PJD110_17.0.0.100(CN01)')
        indian = dict(android_version='17', version_name='CPH2573_17.0.0.100(EX01)')
        older = dict(android_version='16', version_name='CPH2573_16.0.10.501(EX01)')
        self.assertEqual(template_subtree('12', 'IN', cn), 'cos')
        self.assertEqual(template_subtree('12', 'IN', indian), 'cos_global')
        self.assertEqual(template_subtree('12', 'IN', older), 'oos')
        self.assertEqual(template_subtree('12', 'IN'), 'oos')
        self.assertEqual(image_folder('12', 'IN', 'cos_global'), 'COS_FILES_HERE')
        self.assertEqual(image_folder('12', 'IN', 'oos'), 'OOS_FILES_HERE')
        catalog = Catalog()
        self.assertEqual(catalog.selection('Oneplus 12', 'SuperHybrid Flasher', 'IN', indian)[2],
                         ROOT / 'flasher_scripts/12/cos_global/super')
        self.assertEqual(catalog.selection('Oneplus 12', 'SuperHybrid Flasher', 'IN', older)[2],
                         ROOT / 'flasher_scripts/12/oos/super')
        self.assertEqual(catalog.selection('Oneplus 12', 'RegionalHybrid Flasher', 'CN', cn)[2],
                         ROOT / 'flasher_scripts/12/cos/regional')
        self.assertEqual(catalog.selection('Oneplus 12', 'RegionalHybrid Flasher', 'IN', indian)[2],
                         ROOT / 'flasher_scripts/12/cos_global/regional')
        self.assertEqual(catalog.selection('Oneplus 12', 'RegionalHybrid Flasher', 'IN', older)[2],
                         ROOT / 'flasher_scripts/12/oos/regional')

    def test_oneplus12_cos_global_template_has_no_cn_bloat_logic(self):
        template = ROOT / 'flasher_scripts/12/cos_global/super'
        for relative in ('Super_Flasher_COS.bat', 'Super_Flasher_COS.sh',
                         'META-INF/com/google/android/update-binary',
                         'META-INF/com/google/android/updater-script',
                         'META-INF/com/google/android/helpers/volprompt'):
            self.assertTrue((template / relative).is_file(), relative)
        for name in ('Super_Flasher_COS.bat', 'Super_Flasher_COS.sh'):
            text = (template / name).read_text(encoding='utf-8')
            self.assertIn('Oneplus 12 - COS Global Super Flasher', text)
            self.assertIn('super.img', text)
            self.assertNotIn('chinese bloat', text.lower())
            self.assertNotIn('OOS_FILES_HERE', text)
            self.assertNotIn('system_dlkm_oki', text)
        updater = (template / 'META-INF/com/google/android/updater-script').read_text(encoding='utf-8')
        self.assertIn('package_extract_file("super.img", "/sdcard/super.img")', updater)
        self.assertIn('simg2img", "/sdcard/super.img", "/dev/block/by-name/super"', updater)
        self.assertIn('helpers/volprompt', updater)
        self.assertIn('ABL_FILES_HERE/abl_16.0.3.500.img', updater)
        self.assertNotIn('pack_super', updater)
        self.assertNotIn('my_preload', updater)
        self.assertNotIn('system_dlkm_oki', updater)

    def test_oneplus12_superhybrid_scripts_offer_bootloader_access_choice(self):
        templates = {
            'oos': 'flasher_scripts/12/oos/super/Super_Flasher',
            'cos': 'flasher_scripts/12/cos/super/Super_Flasher_COS',
            'cos_global': 'flasher_scripts/12/cos_global/super/Super_Flasher_COS',
        }
        for family, prefix in templates.items():
            images = 'OOS_FILES_HERE' if family == 'oos' else 'COS_FILES_HERE'
            with self.subTest(family=family):
                sh = (ROOT / (prefix + '.sh')).read_text(encoding='utf-8')
                bat = (ROOT / (prefix + '.bat')).read_text(encoding='utf-8')
                self.assertIn('Keep bootloader access by flashing ABL 16.0.3.500? (y/N):', sh)
                self.assertIn(f'"$FASTBOOT" flash --slot=all abl {images}/abl.img', sh)
                self.assertIn('"$FASTBOOT" flash --slot=all abl ABL_FILES_HERE/abl_16.0.3.500.img', sh)
                self.assertIn(f'%fastboot% flash --slot=all abl {images}\\abl.img', bat)
                self.assertIn('%fastboot% flash --slot=all abl ABL_FILES_HERE\\abl_16.0.3.500.img', bat)
                self.assertIn('Keep bootloader access by flashing ABL 16.0.3.500?', bat)
                for text in (sh, bat):
                    self.assertIn('OP12 adaptation by kpgc10kai', text)
                    self.assertIn('abl.img', text)
                    self.assertIn('abl_16.0.3.500.img', text)
                template = ROOT / prefix.rsplit('/', 1)[0]
                recovered = (template / 'META-INF/com/google/android/updater-script').read_text(encoding='utf-8')
                self.assertIn('helpers/volprompt', recovered)
                self.assertIn('OP12 adaptation by kpgc10kai', recovered)
                self.assertIn('ABL_FILES_HERE/abl_16.0.3.500.img', recovered)
                self.assertIn(f'{images}/abl.img', recovered)

    def test_oneplus12_regionalhybrid_templates_cover_all_families(self):
        catalog = Catalog()
        self.assertEqual(catalog.regions('Oneplus 12', 'RegionalHybrid Flasher'),
                         ['GLO', 'EU', 'IN', 'NA', 'CN'])
        for region in ('GLO', 'EU', 'IN', 'NA', 'CN'):
            self.assertEqual(catalog.selection('Oneplus 12', 'RegionalHybrid Flasher', region)[1],
                             'BUILD_REGIONAL.sh')
        families = {
            'oos': ('OOS Regional Flasher', 'Regional_Flasher', 'OOS_FILES_HERE'),
            'cos': ('COS Regional Flasher', 'Regional_Flasher_COS', 'COS_FILES_HERE'),
            'cos_global': ('COS Global Regional Flasher', 'Regional_Flasher_COS', 'COS_FILES_HERE'),
        }
        logical = ('my_bigball', 'my_carrier', 'my_company', 'my_engineering', 'my_heytap',
                   'my_manifest', 'my_preload', 'my_product', 'my_region', 'my_stock', 'odm',
                   'product', 'system', 'system_dlkm', 'system_ext', 'vendor', 'vendor_dlkm')
        for family, (title, stem, folder) in families.items():
            template = ROOT / 'flasher_scripts/12' / family / 'regional'
            for relative in (stem + '.bat', stem + '.sh',
                             'META-INF/com/google/android/update-binary',
                             'META-INF/com/google/android/updater-script',
                             'META-INF/com/google/android/helpers/pack_super_regional',
                             'META-INF/com/google/android/helpers/volprompt'):
                self.assertTrue((template / relative).is_file(), relative)
            sh = (template / (stem + '.sh')).read_text(encoding='utf-8')
            bat = (template / (stem + '.bat')).read_text(encoding='utf-8')
            self.assertIn(f'Oneplus 12 - {title}', sh)
            self.assertIn(f'Oneplus 12 - {title}', bat)
            self.assertIn('OP12 adaptation by kpgc10kai', sh)
            for text, separator in ((sh, '/'), (bat, '\\')):
                self.assertNotIn('SuperHybrid package is incomplete', text)
                self.assertNotIn('system_dlkm_oki', text)
                self.assertIn('abl.img', text)
                self.assertIn('abl_16.0.3.500.img', text)
                self.assertIn('Keep bootloader access by flashing ABL 16.0.3.500?', text)
                self.assertEqual(text.count('flash super super.img'), 1)
                if family == 'cos':
                    self.assertIn('full chinese bloat', text.lower())
                    self.assertIn(f'my_preload_a OOS_FILES_HERE{separator}my_preload.img', text)
                else:
                    self.assertNotIn('chinese bloat', text.lower())
            self.assertIn('if [[ -f super.img ]]; then', sh)
            self.assertIn('if exist "super.img" (', bat)
            self.assertIn('PARTITIONS=(', sh)
            self.assertIn('set "partitions=', bat)
            self.assertIn(f'"$FASTBOOT" flash "${{p}}_a" "{folder}/${{p}}.img"', sh)
            self.assertIn(f'%fastboot% flash %%P_a {folder}\\%%P.img', bat)
            if family == 'cos_global':
                self.assertNotIn('OOS_FILES_HERE', sh + bat)
            updater = (template / 'META-INF/com/google/android/updater-script').read_text(encoding='utf-8')
            self.assertIn('ABL_FILES_HERE/abl_16.0.3.500.img', updater)
            self.assertIn('helpers/pack_super_regional', updater)
            self.assertNotIn('package_extract_file("super.img"', updater)
            self.assertNotIn('system_dlkm_oki', updater)
            self.assertIn('if (run_program("/tmp/volprompt") == 0) then', updater)
            for partition in logical:
                self.assertIn(f'package_extract_file("{folder}/{partition}.img", "/sdcard/out/{partition}.img")', updater)
            if family == 'cos':
                self.assertIn('Do you want full chinese bloat?', updater)
                self.assertIn('package_extract_file("OOS_FILES_HERE/my_preload.img"', updater)
            else:
                self.assertNotIn('chinese bloat', updater.lower())
            if family == 'cos_global':
                self.assertNotIn('OOS_FILES_HERE', updater)

    def test_ota_validation_rejects_incremental_and_placeholder(self):
        with tempfile.TemporaryDirectory() as folder:
            ota = Path(folder) / 'test.zip'
            with zipfile.ZipFile(ota, 'w') as z:
                z.writestr('PLACEHOLDER.txt', 'not firmware')
            with self.assertRaises(BuildError):
                validate_ota(ota)
            make_ota(ota, {'boot': b'\0' * 4096})
            self.assertEqual(validate_ota(ota)[0], '1.2.3.4')
            make_ota(ota, {'boot': b'\0' * 4096}, operation_type=4)
            with zipfile.ZipFile(ota) as z:
                payload = z.read('payload.bin')
            with zipfile.ZipFile(ota, 'w') as z:
                z.writestr('payload.bin', payload)
                z.writestr('META-INF/com/android/metadata', 'pre-build=old\nversion_name=1.2.3.4\n')
            with self.assertRaisesRegex(BuildError, 'incremental'):
                validate_ota(ota)

    def test_url_cleanup_and_literal_argument_passing(self):
        self.assertEqual(clean_source('  "https://host/ota?a=1\\u0026b=2"  '), 'https://host/ota?a=1&b=2')
        malicious = 'https://host/ota?x=$(touch /tmp/should-never-exist)&a=1'
        values = dict(output='/tmp/build dir', device='Oneplus 13', kind='SuperHybrid Flasher', region='GLO', ota=malicious, base='')
        command = Runtime().command(values, 'build', '/tmp/cancel marker')
        self.assertEqual(command[command.index('--ota') + 1], malicious)
        self.assertEqual(command[command.index('--output') + 1], str(Path(values['output']).resolve()))

    def test_windows_native_command_preserves_paths_and_url(self):
        with patch('flasher_builder.runtime.sys.platform', 'win32'):
            runtime = Runtime('Ubuntu Test')
        self.assertEqual(runtime.prefix, [])
        values = dict(output='Output Folder', device='Oneplus Ace 6', kind='SuperHybrid Flasher', region='IN', ota='https://host/ota?a=1&b=2', base='base OTA.zip')
        with patch.object(runtime, 'path', side_effect=lambda p: '/mapped/' + str(p)):
            command = runtime.command(values, 'build', 'cancel file')
        self.assertEqual(command[command.index('--base') + 1], '/mapped/base OTA.zip')
        self.assertEqual(command[command.index('--ota') + 1], values['ota'])
        self.assertNotIn('wsl.exe', command)
        self.assertEqual(command[:2], [sys.executable, '-u'])
        self.assertTrue(command[2].endswith('flasher-worker.py'))

    def test_folder_output_flag_is_opt_in_and_only_applies_to_builds(self):
        values = dict(output='builds', bloat_dir='bloat', device='Oneplus 13',
                      kind='SuperHybrid Flasher', region='GLO', ota='full.zip', base='',
                      download_role='ota', download_path='download.zip')
        runtime = Runtime()
        self.assertNotIn('--no-zip', runtime.command(values, 'build', 'cancel'))
        values['zip_output'] = False
        self.assertIn('--no-zip', runtime.command(values, 'build', 'cancel'))
        for action in ('check', 'test', 'bloat', 'ota'):
            self.assertNotIn('--no-zip', runtime.command(values, action, 'cancel'))

    def test_release_jobs_copy_manifest_without_other_region_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); repo = root / 'repo'; repo.mkdir()
            for name in ('build_scripts', 'scripts', 'otaripper', 'lpmake', 'build_tools_assets', 'Platform-Tools'):
                (repo / name).mkdir()
            template = repo / 'flasher_scripts/13/oos/super'; template.mkdir(parents=True)
            (template / 'template.txt').write_text('template')
            (repo / 'bloat/13/CN_BLOAT').mkdir(parents=True)
            (repo / 'bloat/13/CN_BLOAT/unneeded.img').write_bytes(b'unneeded region image')
            (repo / 'bloat/assets-manifest.json').write_text('{}')
            target = root / 'job'
            normalize_assets(repo, target, '13', template)
            self.assertTrue((target / 'bloat/assets-manifest.json').is_file())
            self.assertFalse((target / 'bloat/13').exists())
            self.assertTrue((target / 'flasher_scripts/13/oos/super/template.txt').is_file())

    def test_child_failure_surfaces(self):
        with self.assertRaisesRegex(BuildError, 'exit 7'):
            Worker().run([sys.executable, '-c', 'raise SystemExit(7)'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX process-group check')
    def test_cancellation_stops_process_group(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / 'cancel'
            pidfile = Path(folder) / 'pid'
            code = 'import os,time; from pathlib import Path; Path(' + repr(str(pidfile)) + ').write_text(str(os.getpid())); time.sleep(30)'
            trigger = threading.Timer(.5, marker.touch)
            trigger.start()
            start = time.monotonic()
            try:
                with self.assertRaises(Cancelled):
                    Worker(marker).run([sys.executable, '-c', code])
                self.assertLess(time.monotonic() - start, 5)
                pid = int(pidfile.read_text())
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
            finally:
                trigger.cancel()

    @unittest.skipUnless(os.name == 'posix', 'Legacy Actions Bash helper')
    def test_failed_asset_download_aborts_staging(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            text = (ROOT / 'scripts/stage_files.sh').read_text()
            # Exercise the actual helper with curl failing; no network required.
            helper = text[:text.index('# -----------------------------\n#      Device Configuration')]
            assets = root / 'assets'; assets.mkdir()
            (assets / 'my_preload').write_text('https://invalid.test/asset')
            command = helper + '\ncurl() { return 22; }\ncopy_bloat_from_folder "$1" assets "$2"\necho UNREACHABLE\n'
            result = subprocess.run(['bash', '-c', command, 'test', str(root), str(root / 'dest')], capture_output=True, text=True)
            self.assertEqual(result.returncode, 22, result.stdout + result.stderr)
            self.assertNotIn('UNREACHABLE', result.stdout)


if __name__ == '__main__':
    unittest.main()
