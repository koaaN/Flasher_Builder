"""Firmware family and package paths that cannot be inferred from the region."""


def coloros(device, region):
    return device == 'X9U' or region == 'CN'


def android17_cos_subtree(metadata):
    """Return the COS variant selected by Android 17 OTA metadata, if any.

    OxygenOS was merged into ColorOS for Android 17. CN builds keep the CN
    bloat chooser and use the existing ``cos`` template; non-CN builds use the
    separate COS Global template and keep their regional bloat in super.img.
    """
    try:
        major = int(str(metadata.get('android_version', '')).split('.', 1)[0])
    except (TypeError, ValueError):
        return None
    if major < 17:
        return None
    version = str(metadata.get('version_name', '')).strip()
    if version.endswith('(CN01)'):
        return 'cos'
    if version.endswith('(EX01)'):
        return 'cos_global'
    return None


def template_subtree(device, region, metadata=None):
    if device == 'X9U':
        return 'cos'
    if metadata:
        android17 = android17_cos_subtree(metadata)
        if android17:
            return android17
    return 'cos' if coloros(device, region) else 'oos'


def image_folder(device, region, subtree=None):
    if device == 'X9U':
        return 'OTA_FILES_HERE'
    if subtree == 'cos_global':
        return 'COS_FILES_HERE'
    return 'COS_FILES_HERE' if region == 'CN' else 'OOS_FILES_HERE'
