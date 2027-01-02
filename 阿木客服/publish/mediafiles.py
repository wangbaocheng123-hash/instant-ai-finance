"""本机成片目录。只登记相对文件名及版本信息，视频留在原处。"""

import base64
import ctypes as ct
import json
import os
import stat
import struct
import uuid
import zlib
from contextlib import contextmanager, ExitStack
from pathlib import Path
from formats import PLATFORM_GROUPS


EXTENSIONS = {
    'video': {'.mp4', '.mov', '.m4v', '.webm'},
    'cover': {'.jpg', '.jpeg', '.png', '.webp'},
}
PLATFORMS = {k: label for group in PLATFORM_GROUPS.values() for k, label in group.items()}
MAX_ENTRIES, MAX_MEDIA, MAX_DIRS = 2048, 256, 256
MAX_MANIFEST = 512000
MAX_LIBRARY_METADATA = 8 * 1024 * 1024


def _ordinary(path, folder=False):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f'不支持符号链接、目录联接或云占位文件：{path.name}')
    if folder:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f'请选择作品文件夹：{path.name}')
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise ValueError(f'请选择独立的本地文件：{path.name}')
    return info


def _directory(path):
    if not isinstance(path, (str, Path)) or not path or '\x00' in str(path):
        raise ValueError('请选择本机上的绝对路径。')
    p = Path(path)
    if not p.is_absolute() or '..' in p.parts or str(path).startswith(('\\\\', '//')):
        raise ValueError('请选择本机上的绝对路径，不支持网络路径或上级目录。')
    if os.name == 'nt':
        if (len(p.drive) != 2 or ct.windll.kernel32.GetDriveTypeW(p.anchor) not in (2, 3, 6)
                or any(':' in part or part.endswith(('.', ' ')) for part in p.parts[1:])):
            raise ValueError('请选择本机磁盘上的文件夹。')
    # 先检查每一级目录，不能先 resolve 再丢失联接、符号链接的信息。
    for item in (*reversed(p.parents), p):
        _ordinary(item, True)
    return p.resolve(strict=True)


def _filename(name):
    if (not isinstance(name, str) or not name or name in ('.', '..')
            or any(c in name for c in ('/', '\\', ':', '\x00')) or name.endswith(('.', ' '))):
        raise ValueError('只支持作品文件夹内的文件名。')
    return name


def _entries(directory):
    with os.scandir(directory) as iterator:
        for i, entry in enumerate(iterator):
            if i >= MAX_ENTRIES:
                raise ValueError(f'文件夹超过 {MAX_ENTRIES} 项，请分批整理。')
            yield entry


def _unique_pairs(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError('重复字段')
    return obj


def _manifest(path, size):
    if size > MAX_MANIFEST:
        raise ValueError('发布资料.json 超过 500 KB。')
    with path.open('rb') as f:
        raw = f.read(MAX_MANIFEST + 1)
    if len(raw) != size:
        raise ValueError('发布资料.json 读取时发生变化，请重新扫描。')
    try:
        doc = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_unique_pairs)
        # 拦截超深嵌套、孤立代理字符和 JSON 不支持的非有限数字。
        json.dumps(doc, ensure_ascii=False, allow_nan=False).encode('utf-8')
    except (ValueError, RecursionError):
        raise ValueError('发布资料.json 无法解析，请检查 UTF-8 编码和格式。') from None
    if (not isinstance(doc, dict) or type(doc.get('schema', 1)) is not int
            or doc.get('schema', 1) != 1 or not isinstance(doc.get('common', {}), dict)
            or not isinstance(doc.get('platforms', {}), dict)
            or not isinstance(doc.get('keywords', []), list)):
        raise ValueError('发布资料.json 格式或版本不支持。')
    for part in [doc.get('common', {}), *doc.get('platforms', {}).values()]:
        if (not isinstance(part, dict) or not isinstance(part.get('tags', []), list)
                or any(not isinstance(part.get(key, ''), str)
                       for key in ('title', 'body', 'account', 'mount', 'video', 'cover'))):
            raise ValueError('发布资料.json 中的文案或平台资料格式有误。')
        for kind in EXTENSIONS:
            if part.get(kind):
                _filename(part[kind])
    return doc


def _work(directory):
    files, manifest = [], {}
    for entry in _entries(directory):
        path = directory / entry.name
        meta = path.name.lower() == '发布资料.json'
        if not meta and path.suffix.lower() not in EXTENSIONS['video'] | EXTENSIONS['cover']:
            continue
        _filename(path.name)
        st = _ordinary(path)
        if meta:
            manifest = _manifest(path, st.st_size)
        else:
            if len(files) >= MAX_MEDIA:
                raise ValueError(f'单件作品素材超过 {MAX_MEDIA} 个，请精简文件夹。')
            files.append({'name': path.name, 'size': st.st_size, 'mtime': str(st.st_mtime_ns)})
    if not any(Path(f['name']).suffix.lower() in EXTENSIONS['video'] for f in files):
        raise ValueError('文件夹顶层没有 MP4、MOV、M4V 或 WebM 成片。')
    files.sort(key=lambda f: f['name'].casefold())
    return {'name': directory.name, 'path': str(directory), 'files': files, 'manifest': manifest}


def scan(path, library=False):
    """扫描指定作品或素材库下的一级目录，不递归。单件作品错误直接报错。"""
    works, warnings = [], []
    try:
        root = _directory(path)
        if not library:
            works.append(_work(root))
        else:
            count = total = 0
            for entry in _entries(root):
                if not (entry.is_dir(follow_symlinks=False) or entry.is_symlink()):
                    continue
                count += 1
                if count > MAX_DIRS:
                    raise ValueError(f'素材库超过 {MAX_DIRS} 个目录，请分批选择。')
                try:
                    work = _work(_directory(root / entry.name))
                except (OSError, ValueError) as exc:
                    warnings.append(f'已跳过 {entry.name}：{exc}')
                    continue
                total += len(json.dumps(work, ensure_ascii=False).encode('utf-8'))
                if total > MAX_LIBRARY_METADATA:
                    raise ValueError('作品库资料总量过大，请分批导入。')
                works.append(work)
            works.sort(key=lambda w: w['name'].casefold())
            if not works and not warnings:
                warnings.append('素材库下没有作品目录，请检查所选层级。')
    except OSError as exc:
        raise ValueError(f'读取本地素材失败，请检查磁盘和访问权限。{exc}') from None
    return {'works': works, 'warnings': warnings}


def _registered(work, file_name, kind):
    _filename(file_name)
    if kind not in EXTENSIONS or Path(file_name).suffix.lower() not in EXTENSIONS[kind]:
        raise ValueError('文件类型不匹配，请重新选择。')
    hits = [f for f in work['files'] if f['name'] == file_name]
    if len(hits) != 1:
        raise ValueError(f'原绑定文件缺失或未登记，请重新选择：{file_name}')
    if hits[0]['size'] <= 0:
        raise ValueError(f'文件为空，请更换：{file_name}')
    return hits[0]


def verify(work, file_name, kind):
    entry = _registered(work, file_name, kind)
    try:
        root = _directory(work['path'])
        path = root / file_name
        st = _ordinary(path)
        if path.resolve(strict=True).parent != root:
            raise ValueError('素材路径超出作品文件夹。')
    except OSError:
        raise ValueError(f'文件已移走或无法读取，请重新扫描：{file_name}') from None
    if st.st_size != entry['size'] or str(st.st_mtime_ns) != entry['mtime']:
        raise ValueError(f'文件已变化，请重新扫描并核对：{file_name}')
    return path


def match(work, platform, kind, manual=''):
    """仅对已登记文件做名称匹配，执行前另调用 verify 核对磁盘版本。"""
    if platform not in PLATFORMS or kind not in EXTENSIONS:
        raise ValueError('未知平台或素材类型。')
    if manual:
        return _registered(work, manual, kind)['name']
    common = '成片' if kind == 'video' else '封面'
    stems = [PLATFORMS[platform].lower() + '_' + common]
    # Only the original four destinations have an orientation preset.
    if platform in ('bili', 'dy', 'xhs', 'wxv'):
        wide = platform == 'bili'
        preset = ('横版' if wide else '竖版') if kind == 'video' else ('16x9' if wide else '3x4')
        stems.append(common + '_' + preset)
    for stem in [*stems, common]:
        hits = [f['name'] for f in work['files']
                if Path(f['name']).suffix.lower() in EXTENSIONS[kind]
                and Path(f['name']).stem.lower() == stem]
        if len(hits) > 1:
            raise ValueError(f'{common}同级有多个文件，请手选：' + '、'.join(hits))
        if hits:
            return _registered(work, hits[0], kind)['name']
    raise ValueError(f'未匹配到{common}，请手动选择。')


# 通过系统 COM 接口使用文件夹选择器及 Windows Imaging Component，无须分发额外依赖。
_ptr, _uint = ct.c_void_p, ct.c_uint


def _guid(value):
    return (ct.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le)


def _method(obj, slot, result, *types):
    table = ct.cast(obj, ct.POINTER(ct.POINTER(_ptr))).contents
    return ct.WINFUNCTYPE(result, _ptr, *types)(table[slot])


def _call(obj, slot, types, *args):
    result = _method(obj, slot, ct.c_long, *types)(obj, *args)
    if result < 0:
        raise OSError(result & 0xffffffff, 'Windows 组件操作失败')


@contextmanager
def _objects(clsid, iid):
    with ExitStack() as stack:
        ole = ct.windll.ole32
        hr = ole.CoInitializeEx(None, 2)
        if hr >= 0:
            stack.callback(ole.CoUninitialize)
        elif hr & 0xffffffff != 0x80010106:  # 已由宿主以其他线程模型初始化
            raise OSError('Windows 组件初始化失败')

        def keep(obj):
            stack.callback(_method(obj, 2, _uint), obj)  # IUnknown::Release
            return obj

        obj = _ptr()
        if ole.CoCreateInstance(_guid(clsid), None, 1, _guid(iid), ct.byref(obj)) < 0:
            raise OSError('Windows 组件创建失败')
        yield keep(obj), keep


def choose_folder():
    """IFileOpenDialog，用户取消时返回空串。"""
    if os.name != 'nt':
        raise ValueError('请直接填写作品文件夹路径。')
    try:
        with _objects('dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7',
                      'd57c7288-d4ad-4768-be02-9d969532d960') as (dlg, keep):
            _call(dlg, 9, [_uint], 0x868)  # PICKFOLDERS, FORCEFILESYSTEM, PATHMUSTEXIST, NOCHANGEDIR
            _call(dlg, 17, [ct.c_wchar_p], '阿木客服 · 选择作品文件夹或素材库')
            _call(dlg, 3, [_ptr], None)
            item, name = _ptr(), _ptr()
            _call(dlg, 20, [_ptr], ct.byref(item))
            _call(keep(item), 5, [_uint, _ptr], 0x80058000, ct.byref(name))
            try:
                return ct.wstring_at(name)
            finally:
                ct.windll.ole32.CoTaskMemFree(name)
    except OSError as exc:
        if exc.errno == 0x800704c7:
            return ''
        raise ValueError('无法打开文件夹选择窗口，请直接填写路径。') from None


def _png(width, height, pixels):
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))

    stride = width * 4
    raw = b''.join(b'\x00' + pixels[i:i+stride] for i in range(0, len(pixels), stride))
    header = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(raw, 3)) + chunk(b'IEND', b''))


def _preview(path):
    with _objects('cacaf262-9370-4615-a13b-9f5539da4c0a',
                  'ec5ec8a9-c395-4314-9c77-54d7a935ff70') as (factory, keep):
        decoder, frame = _ptr(), _ptr()
        _call(factory, 3, [ct.c_wchar_p, _ptr, _uint, _uint, _ptr],
              str(path), None, 0x80000000, 0, ct.byref(decoder))
        _call(keep(decoder), 13, [_uint, _ptr], 0, ct.byref(frame))
        width, height = _uint(), _uint()
        _call(keep(frame), 3, [_ptr, _ptr], ct.byref(width), ct.byref(height))
        w, h = width.value, height.value
        if not w or not h or max(w, h) > 16384 or w * h > 24000000:
            raise ValueError('封面尺寸过大或无效，无法在此预览。')
        if max(w, h) > 640:
            scale = 640 / max(w, h)
            w, h = max(1, round(w * scale)), max(1, round(h * scale))
            scaler = _ptr()
            _call(factory, 11, [_ptr], ct.byref(scaler))
            _call(keep(scaler), 8, [_ptr, _uint, _uint, _uint], frame, w, h, 3)
            frame = scaler
        rgba = _ptr()
        fmt = _guid('f5c7ad2d-6a8d-43dd-a7a8-a29935261ae9')
        if ct.windll.windowscodecs.WICConvertBitmapSource(fmt, frame, ct.byref(rgba)) < 0:
            raise OSError('无法转换图片')
        pixels = ct.create_string_buffer(w * h * 4)
        _call(keep(rgba), 7, [_ptr, _uint, _uint, _ptr], None, w * 4, len(pixels), pixels)
        return _png(w, h, pixels.raw)


def thumbnail(work, file_name):
    path = verify(work, file_name, 'cover')
    try:
        if path.stat().st_size > 32 * 1024 * 1024:
            raise ValueError('封面超过 32 MB，无法在此预览。')
        if os.name != 'nt':
            raise ValueError('封面预览需要 Windows 图像组件。')
        data = _preview(path)
    except OSError:
        raise ValueError('系统无法解码该封面，请检查图片或改用 JPG、PNG。') from None
    return 'data:image/png;base64,' + base64.b64encode(data).decode('ascii')
