"""本地成片的展示规格。跳过媒体数据，只读取有限的 ISO BMFF / QuickTime 头。"""

import os
from pathlib import Path
import struct


class _Reader:
    def __init__(self, stream):
        self.stream = stream
        self.remaining = 64 * 1024
        self.boxes_left = 1024

    def read(self, offset, size, end):
        if size > self.remaining or offset + size > end:
            raise ValueError
        self.remaining -= size
        self.stream.seek(offset)
        result = self.stream.read(size)
        if len(result) != size:
            raise ValueError
        return result

    def boxes(self, start, end):
        while start < end:
            self.boxes_left -= 1
            if self.boxes_left < 0:
                raise ValueError
            size, kind = struct.unpack('>I4s', self.read(start, 8, end))
            header = 8
            if size == 1:  # 64 位扩展长度
                size, = struct.unpack('>Q', self.read(start + 8, 8, end))
                header = 16
            elif size == 0:
                size = end - start
            if size < header or start + size > end:
                raise ValueError
            yield kind, start + header, start + size
            start += size

    def duration(self, start, end):
        version = self.read(start, 1, end)[0]
        if version not in (0, 1):
            raise ValueError
        length = 8 if version else 4
        data = self.read(start + 4 + 2 * length, 4 + length, end)
        scale, ticks = struct.unpack('>IQ' if version else '>II', data)
        if not scale or ticks in (0, (1 << (8 * length)) - 1):
            raise ValueError
        return max(1, (ticks + scale // 2) // scale)

    def track(self, start, end):
        header = None
        video = False
        for kind, p, q in self.boxes(start, end):
            if kind == b'tkhd':
                header = p, q
            elif kind == b'mdia':
                for tag, a, b in self.boxes(p, q):
                    if tag == b'hdlr':
                        video = self.read(a + 8, 4, b) == b'vide'
        if not (video and header):
            return None
        p, q = header
        flags = self.read(p, 4, q)
        if flags[0] not in (0, 1):
            return None
        # tkhd 的显示宽高为 16.16 定点数。旋转 90° 或 270° 时交换显示轴。
        matrix = self.read(p + (52 if flags[0] else 40), 44, q)
        a, b, u, c, d, v, _, _, w, width, height = struct.unpack('>9i2I', matrix)
        width, height = (width + 32768) >> 16, (height + 32768) >> 16
        if not width or not height or u or v or w != 1 << 30:
            return None
        if a == d == 0 and b and c:
            width, height = height, width
        elif b or c or not a or not d:
            return None  # 未知变换，避免误判方向
        return bool(flags[3] & 1), width * height, width, height

    def describe(self):
        duration = track = None
        for kind, p, q in self.boxes(0, self.stream.seek(0, os.SEEK_END)):
            if kind != b'moov':
                continue
            for tag, a, b in self.boxes(p, q):
                if tag == b'mvhd':
                    duration = self.duration(a, b)
                elif tag == b'trak':
                    candidate = self.track(a, b)
                    # 多视频轨优先采用已启用、显示面积最大的轨道。
                    if candidate and (track is None or candidate > track):
                        track = candidate
        if not (track and duration):
            return ''
        width, height = track[2:]
        hours, remainder = divmod(duration, 3600)
        minutes, seconds = divmod(remainder, 60)
        clock = (f'{hours:02}:' if hours else '') + f'{minutes:02}:{seconds:02}'
        orientation = '横版' if width > height else '竖版' if width < height else '方形'
        return f'{width} × {height} · {clock} · {orientation}'


def inspect(path: Path) -> str:
    """只用于预览。无法读取的文件、WebM 或不支持的头部返回空串。"""
    try:
        path = Path(path)
        if path.suffix.lower() in ('.mp4', '.mov', '.m4v') and path.is_file():
            with path.open('rb', buffering=0) as stream:
                return _Reader(stream).describe()
    except (OSError, TypeError, ValueError, OverflowError, struct.error):
        pass
    return ''
