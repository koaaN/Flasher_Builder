"""Verify private-release asset selection, caching and image integrity."""
import gzip
import io
import hashlib
import importlib.util
import json
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from flasher_builder.selftest import serve_ranges

spec = importlib.util.spec_from_file_location('materialize_bloat', Path(__file__).resolve().parents[1] / 'scripts/materialize_bloat.py')
assets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assets)


def fixture(raw, encoding='identity'):
    transport = gzip.compress(raw, mtime=0) if encoding == 'gzip' else raw
    checksum = hashlib.sha256(raw).hexdigest()
    obj = dict(asset_id=123, asset_name='test.img' + ('.gz' if encoding == 'gzip' else ''),
               raw_bytes=len(raw), raw_sha256=checksum, bytes=len(transport),
               sha256=hashlib.sha256(transport).hexdigest(), encoding=encoding)
    manifest = dict(schema_version=1, repository='owner/private-repo', tag='bloat-assets-v1',
                    assets={checksum: obj}, files={'bloat/13/CN_BLOAT/my_preload.img': checksum})
    return manifest, obj, transport


class ReleaseAssetTests(unittest.TestCase):
    def multipart_fixture(self):
        raw = b'Multipart firmware fixture\0' * 4096
        manifest, obj, transport = fixture(raw, 'gzip')
        cut = len(transport) // 3
        chunks = [transport[:cut], transport[cut:2*cut], transport[2*cut:]]
        obj['parts'] = [dict(asset_id=i+1, asset_name=f'image.part{i+1}', bytes=len(data),
                            sha256=hashlib.sha256(data).hexdigest()) for i,data in enumerate(chunks)]
        return manifest, obj, raw, chunks

    def test_multipart_gzip_download_is_serial_verified_and_restores_exact_image(self):
        manifest, obj, raw, chunks = self.multipart_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); served = root/'served'; served.mkdir()
            for part,data in zip(obj['parts'],chunks): (served/part['asset_name']).write_bytes(data)
            (root/'manifest.json').write_text(json.dumps(manifest))
            assets.load_manifest(root/'manifest.json')
            with serve_ranges(served) as (url, requests), patch.object(assets, 'release_url', side_effect=lambda repo,tag,name:url+'/'+name):
                assets.materialize(root, root/'cache', manifest, '13', 'SuperHybrid Flasher', 'CN')
            self.assertEqual((root/'bloat/13/CN_BLOAT/my_preload.img').read_bytes(), raw)
            self.assertEqual([name for name,_ in groupby(name for name,_,_ in requests)], [p['asset_name'] for p in obj['parts']])
            self.assertEqual(len(list((root/'cache').iterdir())), 1)

    def test_multipart_cancellation_cleans_temporary_parts_and_preserves_images(self):
        manifest, obj, raw, chunks = self.multipart_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);target=root/'bloat/13/CN_BLOAT/my_preload.img';target.parent.mkdir(parents=True)
            target.write_bytes(b'keep existing image');calls=[]
            def download(url, destination, **kwargs):
                calls.append(url);destination.write_bytes(chunks[len(calls)-1])
                if len(calls)==2:raise InterruptedError('cancelled')
            with patch.object(assets,'download_url',side_effect=download), self.assertRaises(InterruptedError):
                assets.materialize(root,root/'cache',manifest,'13','SuperHybrid Flasher','CN')
            self.assertEqual(target.read_bytes(),b'keep existing image')
            self.assertEqual(list((root/'cache').iterdir()),[])

    def test_multipart_combined_checksum_failure_rejects_the_image(self):
        manifest, obj, raw, chunks = self.multipart_fixture();obj['sha256']='0'*64
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);calls=[]
            def download(url,destination,**kwargs):
                destination.write_bytes(chunks[len(calls)]);calls.append(url)
            with patch.object(assets,'download_url',side_effect=download), self.assertRaisesRegex(assets.AssetError,'SHA-256 mismatch'):
                assets.materialize(root,root/'cache',manifest,'13','SuperHybrid Flasher','CN')
            self.assertFalse((root/'bloat/13/CN_BLOAT/my_preload.img').exists())
            self.assertEqual(list((root/'cache').iterdir()),[])

    def test_multipart_manifest_rejects_invalid_part_size_id_name_and_total(self):
        for change in ({'bytes':0},{'bytes':'invalid'},{'asset_id':0},{'asset_name':'../image'},{'bytes':10**12}):
            manifest,obj,raw,chunks=self.multipart_fixture();obj['parts'][0].update(change)
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'manifest.json';path.write_text(json.dumps(manifest))
                with self.assertRaises(assets.AssetError):assets.load_manifest(path)

    def test_verified_gzip_cache_materializes_original_image(self):
        raw = b'Original image bytes\0' * 4096
        manifest, obj, transport = fixture(raw, 'gzip')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); cache = root / 'cache'; cache.mkdir()
            (cache / (obj['sha256'] + '.img.gz')).write_bytes(transport)
            with patch.object(assets, 'download_url', side_effect=AssertionError('Unexpected download')):
                paths = assets.materialize(root, cache, manifest, '13', 'SuperHybrid Flasher', 'CN')
            self.assertEqual((root / paths[0]).read_bytes(), raw)
            self.assertEqual(len(paths), 1)

    def test_bad_cache_is_redownloaded_and_shared_object_fetched_once(self):
        raw = b'\0' * 4096
        manifest, obj, transport = fixture(raw)
        manifest['files']['bloat/13/CN_BLOAT/my_company.img'] = obj['raw_sha256']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); cache = root / 'cache'; cache.mkdir()
            (cache / (obj['sha256'] + '.img')).write_bytes(b'bad cache')
            def download(url, destination, **kwargs):
                self.assertIn('github.com/owner/private-repo/releases/download/bloat-assets-v1/test.img', url)
                destination.write_bytes(transport)
            with patch.object(assets.shutil, 'which', return_value='/usr/bin/gh'), patch.object(assets, 'download_url', side_effect=download) as run:
                paths = assets.materialize(root, cache, manifest, '13', 'SuperHybrid Flasher', 'CN')
            self.assertEqual(run.call_count, 1)
            self.assertEqual(len(paths), 2)
            for path in paths: self.assertEqual((root / path).read_bytes(), raw)

    def test_transport_integrity_failure_does_not_replace_existing_image(self):
        raw = b'\0' * 4096
        manifest, obj, _ = fixture(raw)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); target = root / next(iter(manifest['files'])); target.parent.mkdir(parents=True)
            target.write_bytes(b'existing custom image')
            def download(url, destination, **kwargs):
                destination.write_bytes(b'not the requested image')
            with patch.object(assets.shutil, 'which', return_value='/usr/bin/gh'), patch.object(assets, 'download_url', side_effect=download):
                with self.assertRaisesRegex(assets.AssetError, 'SHA-256 mismatch'):
                    assets.materialize(root, root / 'cache', manifest, '13', 'SuperHybrid Flasher', 'CN')
            self.assertEqual(target.read_bytes(), b'existing custom image')
            self.assertFalse(list((root / 'cache').glob('*.part-*')))

    def test_download_status_detects_missing_complete_and_corrupt_images(self):
        raw = b'A' * 4096
        manifest, obj, _ = fixture(raw)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); verified = {}
            status = assets.inspect_downloads(manifest, folder, '13', 'SuperHybrid Flasher', 'CN', verified)
            self.assertFalse(status['ready'])
            target = folder / '13/CN_BLOAT/my_preload.img'; target.parent.mkdir(parents=True)
            target.write_bytes(raw)
            self.assertTrue(assets.inspect_downloads(manifest, folder, '13', 'SuperHybrid Flasher', 'CN', verified)['ready'])
            target.write_bytes(b'B' * len(raw))
            self.assertFalse(assets.inspect_downloads(manifest, folder, '13', 'SuperHybrid Flasher', 'CN', verified)['ready'])
            target.unlink()
            self.assertEqual(assets.inspect_downloads(manifest, folder, '13', 'SuperHybrid Flasher', 'CN', verified)['downloaded'], 0)

    def test_chosen_folder_is_reused_by_build_staging_without_download(self):
        raw = b'C' * 4096
        manifest, obj, transport = fixture(raw)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); folder = root / 'chosen'; cache = root / 'cache'; cache.mkdir()
            (cache / (obj['sha256'] + '.img')).write_bytes(transport)
            assets.materialize(root, cache, manifest, '13', 'SuperHybrid Flasher', 'CN', destination=folder)
            chosen = folder / '13/CN_BLOAT/my_preload.img'
            self.assertEqual(chosen.read_bytes(), raw)
            with patch.object(assets, 'download_url', side_effect=AssertionError('Unexpected download')):
                assets.materialize(root / 'job', root / 'empty-cache', manifest, '13', 'SuperHybrid Flasher', 'CN', source=folder)
            self.assertEqual((root / 'job/bloat/13/CN_BLOAT/my_preload.img').read_bytes(), raw)

    def test_local_only_staging_never_falls_back_to_cached_downloads(self):
        manifest, obj, transport = fixture(b'Q' * 4096)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); cache = root / 'cache'; cache.mkdir()
            (cache / (obj['sha256'] + '.img')).write_bytes(transport)
            with patch.object(assets, 'download_url', side_effect=AssertionError('Unexpected download')):
                with self.assertRaisesRegex(assets.AssetError, 'Complete step 2'):
                    assets.materialize(root / 'job', cache, manifest, '13', 'SuperHybrid Flasher', 'CN', source=root / 'missing', local_only=True)
            self.assertFalse((root / 'job/bloat/13/CN_BLOAT/my_preload.img').exists())

    def test_manifest_rejects_path_traversal(self):
        manifest, obj, _ = fixture(b'\0' * 4096)
        manifest['files'] = {'bloat/13/../../escape.img': obj['raw_sha256']}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'manifest.json'; path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(assets.AssetError, 'Unsafe bloat destination'):
                assets.load_manifest(path)

    def test_selection_includes_conversion_fixes_without_other_regions(self):
        manifest = {'files': {p: 'hash' for p in (
            'bloat/Ace6/OOS_BLOAT/system_dlkm_oki.img', 'bloat/Ace6/IN_BLOAT/wrong.img',
            'bloat/13T/FIXES/odm.img', 'bloat/13T/IN_BLOAT/my_company.img',
            'bloat/13T/CN_BLOAT/my_preload.img', 'bloat/13T/GLO_BLOAT/my_preload.img',
            'bloat/13T/GLO_BLOAT/system_dlkm_oki.img')}}
        self.assertEqual(assets.selected_paths(manifest, 'Ace6', 'SuperHybrid Flasher', 'IN'), ['bloat/Ace6/OOS_BLOAT/system_dlkm_oki.img'])
        self.assertEqual(assets.selected_paths(manifest, '13T', 'Super Flasher', 'IN'), ['bloat/13T/FIXES/odm.img', 'bloat/13T/IN_BLOAT/my_company.img'])
        self.assertEqual(assets.selected_paths(manifest, '13T', 'Super Flasher', 'CN'), ['bloat/13T/CN_BLOAT/my_preload.img', 'bloat/13T/GLO_BLOAT/my_preload.img'])

    def test_oneplus12_selects_only_its_region_bloat(self):
        folders = ('CN_BLOAT', 'EU_BLOAT', 'GLO_BLOAT', 'IN_BLOAT', 'NA_BLOAT', 'OOS_BLOAT')
        paths = [f'bloat/12/{folder}/{name}' for folder in folders
                 for name in ('my_company.img', 'my_preload.img')]
        abl = 'bloat/12/ABL/abl_16.0.3.500.img'
        paths.append(abl)
        manifest = {'files': {p: 'hash' for p in paths + [
            'bloat/13/GLO_BLOAT/my_company.img', 'bloat/13/GLO_BLOAT/my_preload.img']}}
        for kind in ('SuperHybrid Flasher', 'RegionalHybrid Flasher'):
            for region in ('GLO', 'EU', 'IN', 'NA'):
                self.assertEqual(assets.selected_paths(manifest, '12', kind, region),
                                 [abl, f'bloat/12/{region}_BLOAT/my_company.img',
                                  f'bloat/12/{region}_BLOAT/my_preload.img'])
            # CN uses the OOS .305 preload for its debloat path.
            self.assertEqual(assets.selected_paths(manifest, '12', kind, 'CN'),
                             [abl, 'bloat/12/CN_BLOAT/my_company.img',
                              'bloat/12/CN_BLOAT/my_preload.img',
                              'bloat/12/OOS_BLOAT/my_preload.img'])
        actual = assets.load_manifest(Path(__file__).resolve().parents[1] / 'bloat/assets-manifest.json')
        alias = 'bloat/12/OOS_BLOAT/my_preload.img'
        self.assertEqual(actual['files'][alias],
                         'e413796aa4b25c4675bf462b5c94d5fccbd1c42ee396acdf0c9bdd711d031c01')
        for kind in ('SuperHybrid Flasher', 'RegionalHybrid Flasher'):
            self.assertIn(alias, assets.selected_paths(actual, '12', kind, 'CN'))


if __name__ == '__main__':
    unittest.main()
