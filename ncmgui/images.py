"""专辑封面：把网易云的图片地址放大、下载，并在内存里缓存。

接口给的 ``al.picUrl`` 默认只有 130×130 左右，塞进黑胶唱片正中间会糊成一团。
网易云的图片服务认 ``param=<宽>y<高>`` 这个查询参数，改一下就能拿到大图，
不必自己缩放（见 :func:`upgrade_url`）。

**只缓存到内存，不落盘。** 封面是一次性的展示数据，为它维护缓存目录、过期和
清理规则不值得；重启后重新下载一张 600×600 的图也就几十毫秒。

本模块的纯函数部分可以直接自检（不需要 QApplication）::

    .venv/bin/python -m ncmgui.images
"""

from __future__ import annotations

import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication

from . import VERSION, theme
from .workers import BackgroundTask

#: 默认取多大的图。600 足够铺满黑胶中心，也不会让内存缓存变得太重。
DEFAULT_SIZE = 600

#: 内存里最多留多少张。一张 600×600 的 ARGB 图约 1.4 MB，24 张约 34 MB。
DEFAULT_CACHE = 24


def upgrade_url(url: str, size: int = DEFAULT_SIZE) -> str:
    """把缩略图地址改成 ``size×size`` 的大图。

    地址可能已经带查询串（``?param=130y130`` 或别的签名参数），所以不能无脑
    拼 ``?param=``。已经带 ``param`` 的就地替换 —— 重复的参数会让服务端取第一个。
    """
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    param = f"{int(size)}y{int(size)}"
    replaced = False
    for position, (key, _value) in enumerate(query):
        if key == "param":
            query[position] = (key, param)
            replaced = True
            break
    if not replaced:
        query.append(("param", param))
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), parts.fragment)
    )


def _opener(proxy: str = ""):
    """按配置构造 opener。空串走系统默认，``direct`` 强制直连。

    与更新器共用 :func:`ncmgui.netutil.normalize_proxy` 的校验规则。
    """
    from .netutil import normalize_proxy

    proxy = normalize_proxy(proxy)
    if proxy == "direct":
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return urllib.request.build_opener()


#: 单张封面的上限。正常封面 < 1 MB；异常图片服务返回超大内容时中止。
MAX_IMAGE_BYTES = 16 * 1024 * 1024


def fetch(
    url: str,
    proxy: str = "",
    timeout: float = 10.0,
    headers: dict[str, str] | tuple[tuple[str, str], ...] | None = None,
) -> bytes:
    """下载一张图片。失败时抛 ``RuntimeError``，消息可以直接给人看。

    ``headers`` 用于需要认证头的封面（Jellyfin/Emby 的 Token 放在请求头里，
    不拼进 URL）。
    """
    if not url:
        raise RuntimeError("没有封面地址")
    from .netutil import media_url

    url = media_url(url)
    request_headers = {
        "User-Agent": f"ncm-studio/{VERSION}",
        "Referer": "https://music.163.com/",
    }
    request_headers.update(dict(headers or {}))
    request = urllib.request.Request(url, headers=request_headers)
    try:
        opener = _opener(proxy)
    except ValueError as exc:
        raise RuntimeError(f"代理设置无效：{exc}") from exc
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(MAX_IMAGE_BYTES + 1)
            if len(data) > MAX_IMAGE_BYTES:
                raise RuntimeError("封面图片过大，已中止")
            return data
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"封面下载失败：HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"封面下载失败：{reason}") from exc


def _read_local_artwork(path: str) -> bytes | None:
    """本地音频的封面。惰性导入，避免 images ↔ covers 的循环依赖。"""
    from .covers import read_artwork

    try:
        return read_artwork(path)
    except Exception:  # noqa: BLE001 - 封面读不出来不该影响播放
        return None


def tint_colors(pixmap: QPixmap | None, *, dark: bool = True) -> tuple[QColor, QColor]:
    """从封面提取一组低饱和背景色，用于歌单详情和沉浸播放页的渐变。

    取小图平均色并压低亮度，避免背景抢过封面和文字。传入空图时返回中性色，
    调用方不需要再判断。
    """
    if pixmap is None or pixmap.isNull():
        return (QColor("#302224"), QColor("#151112")) if dark else (
            QColor("#f3eeee"), QColor("#f6f6f7")
        )
    small = pixmap.scaled(
        16, 16, Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).toImage()
    pixels = []
    bright_pixels = []
    for y in range(small.height()):
        for x in range(small.width()):
            color = small.pixelColor(x, y)
            if color.alpha() < 30:
                continue
            pixels.append(color)
            if color.lightness() >= 72:
                bright_pixels.append(color)
    if not pixels:
        return (QColor("#302224"), QColor("#151112")) if dark else (
            QColor("#f3eeee"), QColor("#f6f6f7")
        )
    # 优先用封面里较亮的区域取色：官方详情页背景是浅色封面主色，
    # 直接平均整张图会被大片黑色/深色压暗，最后混出脏灰。
    sample = bright_pixels or pixels
    avg = QColor(
        sum(c.red() for c in sample) // len(sample),
        sum(c.green() for c in sample) // len(sample),
        sum(c.blue() for c in sample) // len(sample),
    )

    def mix(a: QColor, b: QColor, ratio: float) -> QColor:
        ratio = max(0.0, min(1.0, float(ratio)))
        return QColor(
            round(a.red() * (1 - ratio) + b.red() * ratio),
            round(a.green() * (1 - ratio) + b.green() * ratio),
            round(a.blue() * (1 - ratio) + b.blue() * ratio),
        )

    if dark:
        # 背景保持深色，但带有封面的色相；顶部亮一点、底部沉下去。
        top = mix(QColor("#181416"), avg, 0.48)
        bottom = mix(QColor("#0b0a0c"), avg, 0.18)
        return top, bottom

    # 亮色详情页：保留封面的色相，但把亮度固定到接近白色的高亮阶，
    # 避免深色封面把整个页面拖灰。
    hue = avg.hslHue()
    if hue < 0:
        hue = 0
    saturation = avg.hslSaturation()
    # 官方详情页的浅色背景就是封面主色的高明度版本：
    # 保留封面色相和足够饱和度，只把亮度抬到浅色区间。
    saturation = max(40, min(132, round(saturation * 0.86)))
    top = QColor.fromHsl(hue, saturation, 228)
    bottom = QColor(theme.BG)
    return top, bottom


def placeholder(size: int = 160) -> QPixmap:
    """没有封面时用的渐变方块，中间一个音符。

    需要 :class:`QApplication`（``QPixmap`` 依赖图形平台插件）；只在界面线程里调。
    """
    size = max(16, int(size))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gradient = QRadialGradient(size * 0.5, size * 0.36, size * 0.8)
        gradient.setColorAt(0.0, QColor(theme.PANEL_HI))
        gradient.setColorAt(1.0, QColor(theme.BG_DEEP))
        painter.setBrush(gradient)
        painter.setPen(QPen(QColor(theme.BORDER_HI), max(1, size // 90)))
        painter.drawRoundedRect(1, 1, size - 2, size - 2, size * 0.08, size * 0.08)

        painter.setPen(QPen(QColor(theme.TEXT_MUTE)))
        font = QFont()
        font.setPixelSize(max(12, int(size * 0.42)))
        painter.setFont(font)
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "♪")
    finally:
        painter.end()
    return pixmap


def rounded(pixmap: QPixmap, size: int, radius: float | None = None) -> QPixmap:
    """把封面缩放并裁成圆角方块，供底部条、队列等小尺寸位置使用。"""
    size = max(8, int(size))
    radius = size * 0.16 if radius is None else float(radius)
    scaled = pixmap.scaled(
        size,
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    canvas = QPixmap(size, size)
    canvas.fill(Qt.GlobalColor.transparent)

    painter = QPainter(canvas)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(0.0, 0.0, float(size), float(size), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(
            (size - scaled.width()) // 2, (size - scaled.height()) // 2, scaled
        )
    finally:
        painter.end()
    return canvas


class ImageStore(QObject):
    """按字符串键缓存网络图片（歌单/专辑/歌手封面）。

    与 :class:`CoverStore` 分开：后者的键是歌曲 ID，已经和播放页、底部条绑定，
    语义不能动。这里给发现页、搜索页的封面卡片用，键可以是
    ``playlist:123`` 这样的字符串。

    ``imageReady(key, pixmap)`` 在主线程发出。调用方必须自己比对 key ——
    卡片被复用后，旧图片可能晚到。
    """

    imageReady = Signal(str, QPixmap)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        size: int = 360,
        capacity: int = 64,
        fetcher: Callable[[str], bytes] | None = None,
    ) -> None:
        super().__init__(parent)
        self._size = int(size)
        self._capacity = max(1, int(capacity))
        self._fetcher = fetcher or fetch
        self._cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._pending: set[str] = set()
        self._failed: set[str] = set()
        self._lock = threading.Lock()
        self._tasks: set[BackgroundTask] = set()

    def get(self, key: str) -> QPixmap | None:
        pixmap = self._cache.get(str(key))
        if pixmap is not None:
            self._cache.move_to_end(str(key))
        return pixmap

    def put(self, key: str, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        key = str(key)
        self._cache[key] = pixmap
        self._cache.move_to_end(key)
        while len(self._cache) > self._capacity:
            self._cache.popitem(last=False)
        self._emit(key, pixmap)

    def clear(self) -> None:
        self._cache.clear()
        with self._lock:
            self._pending.clear()
            self._failed.clear()

    def request(self, key: str, url: str) -> QPixmap | None:
        """确保图片正在下载。已缓存时立即返回，否则返回 ``None``。"""
        key = str(key)
        cached = self.get(key)
        if cached is not None:
            return cached
        url = upgrade_url(str(url or ""), self._size)
        if not url:
            return None
        with self._lock:
            if key in self._pending or key in self._failed:
                return None
            self._pending.add(key)

        task = BackgroundTask(lambda: self._fetcher(url), parent=self)
        self._tasks.add(task)

        def done(data: object) -> None:
            self._finish(key)
            self._tasks.discard(task)
            image = QPixmap()
            if isinstance(data, (bytes, bytearray)) and image.loadFromData(bytes(data)):
                self.put(key, image)
            else:
                with self._lock:
                    self._failed.add(key)

        def failed(_message: str) -> None:
            self._finish(key)
            self._tasks.discard(task)
            with self._lock:
                self._failed.add(key)

        task.done.connect(done)
        task.failed.connect(failed)
        task.start()
        return None

    def _finish(self, key: str) -> None:
        with self._lock:
            self._pending.discard(key)

    def _emit(self, key: str, pixmap: QPixmap) -> None:
        try:
            self.imageReady.emit(str(key), pixmap)
        except RuntimeError:
            pass


class CoverStore(QObject):
    """按歌曲 ID 缓存封面，后台下载，晚到的旧结果直接丢掉。

    ``coverReady(song_id, pixmap)`` 在主线程发出。调用方收到后先比一下
    ``song_id`` 是不是当前这首 —— 切歌很快时，前面那首的封面可能后到。
    """

    #: 歌曲 ID 必须用 ``qint64``。网易云的新歌 ID 早已超过 32 位
    #: （例如 3388734818），而 PySide6 的 ``Signal(int, ...)`` 对应 C++ 的
    #: ``int``，会把 ID 截成负数（同一个 ID 发出后变成 -906232478）。接收方
    #: 拿它和 ``_cover_id`` 一比就对不上，封面永远停在占位图 —— 图其实早就
    #: 下载好并进了缓存。
    coverReady = Signal("qint64", QPixmap)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        size: int = DEFAULT_SIZE,
        capacity: int = DEFAULT_CACHE,
        fetcher: Callable[..., bytes] | None = None,
    ) -> None:
        super().__init__(parent)
        self._size = int(size)
        self._capacity = max(1, int(capacity))
        self._fetcher = fetcher or fetch
        self._cache: OrderedDict[int, QPixmap] = OrderedDict()
        self._pending: set[int] = set()
        self._lock = threading.Lock()
        self._tasks: set[BackgroundTask] = set()

    # ------------------------------------------------------------ 查询

    def get(self, song_id: int | None) -> QPixmap | None:
        """取已缓存的封面；没有返回 ``None``。命中会刷新 LRU 位置。"""
        if song_id is None:
            return None
        pixmap = self._cache.get(int(song_id))
        if pixmap is not None:
            self._cache.move_to_end(int(song_id))
        return pixmap

    def put(self, song_id: int, pixmap: QPixmap) -> None:
        """直接塞一张（截图演示、或调用方自己拿到了图）。"""
        if pixmap.isNull():
            return
        self._cache[int(song_id)] = pixmap
        self._cache.move_to_end(int(song_id))
        while len(self._cache) > self._capacity:
            self._cache.popitem(last=False)
        self._emit(song_id, pixmap)

    def clear(self) -> None:
        self._cache.clear()
        with self._lock:
            self._pending.clear()

    # ------------------------------------------------------------ 请求

    def request(self, song) -> QPixmap | None:
        """确保这首歌的封面正在下载；已缓存时立即返回。

        返回缓存的图或 ``None``；下载完成走 :attr:`coverReady`。
        没有 ``pic_url`` 的（本地文件、接口没给）不发请求。
        """
        song_id = int(getattr(song, "id", 0))
        cached = self.get(song_id)
        if cached is not None:
            return cached

        url = upgrade_url(str(getattr(song, "pic_url", "") or ""), self._size)
        local = str(getattr(song, "path", "") or "")
        if not url and not local:
            return None
        with self._lock:
            if song_id in self._pending:
                return None
            self._pending.add(song_id)

        if local:
            # 本地文件不联网：同名图片或内嵌封面，读不到就不显示
            task = BackgroundTask(lambda: _read_local_artwork(local), parent=self)
        else:
            headers = tuple(getattr(song, "pic_headers", ()) or ())
            task = BackgroundTask(
                lambda: self._fetcher(url, headers=dict(headers)),
                parent=self,
            )
        self._tasks.add(task)

        def done(data: object) -> None:
            self._finish(song_id)
            self._tasks.discard(task)
            image = QPixmap()
            if isinstance(data, (bytes, bytearray)) and image.loadFromData(bytes(data)):
                self.put(song_id, image)

        def failed(_message: str) -> None:
            self._finish(song_id)
            self._tasks.discard(task)

        task.done.connect(done)
        task.failed.connect(failed)
        task.start()
        return None

    def _finish(self, song_id: int) -> None:
        with self._lock:
            self._pending.discard(song_id)

    def _emit(self, song_id: int, pixmap: QPixmap) -> None:
        try:
            self.coverReady.emit(int(song_id), pixmap)
        except RuntimeError:
            pass


# --------------------------------------------------------------------------- #
# 自检
# --------------------------------------------------------------------------- #

def _selftest() -> int:
    from . import ensure_utf8_stdout

    ensure_utf8_stdout()
    failures: list[str] = []

    def check(name: str, got: object, want: object) -> None:
        if got != want:
            failures.append(f"{name}：期望 {want!r}，实际 {got!r}")

    check(
        "没有查询串时补 ?param",
        upgrade_url("https://p1.music.126.net/a.jpg"),
        "https://p1.music.126.net/a.jpg?param=600y600",
    )
    check(
        "已有查询串时用 &",
        upgrade_url("https://p1.music.126.net/a.jpg?x=1"),
        "https://p1.music.126.net/a.jpg?x=1&param=600y600",
    )
    check(
        "已有的 param 就地替换（不重复）",
        upgrade_url("https://p1.music.126.net/a.jpg?param=130y130"),
        "https://p1.music.126.net/a.jpg?param=600y600",
    )
    check(
        "自定义尺寸",
        upgrade_url("https://a/b.jpg", 200),
        "https://a/b.jpg?param=200y200",
    )
    check("空地址返回空串", upgrade_url(""), "")
    check("空白地址返回空串", upgrade_url("   "), "")

    # 缓存部分需要 QPixmap；无显示环境下用 offscreen，没有就跳过
    app = QApplication.instance()
    created = False
    if app is None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            app = QApplication([])
            created = True
        except Exception:  # noqa: BLE001 - 起不来就只少测这一块
            app = None
    if app is not None:
        store = CoverStore(capacity=2)
        one = placeholder(32)
        check("占位图尺寸", (one.width(), one.height()), (32, 32))
        store.put(1, one)
        check("put 后能取到", store.get(1) is one, True)
        store.put(2, one)
        store.put(3, one)
        check("超出容量时淘汰最久未用", store.get(1), None)
        check("最近放入的还在", store.get(3) is one, True)
        store.get(2)
        store.put(4, one)
        check("命中会刷新 LRU 位置", store.get(3), None)
        check("刚命中的那张还在", store.get(2) is one, True)

        # 歌曲 ID 超过 32 位时，coverReady 不能把它截断。之前信号声明成
        # ``Signal(int, ...)``，3388734818 发出去变成 -906232478，播放页
        # 和底部播放条都认不出这是当前歌曲的封面，一直显示占位图
        big_id = 3388734818
        seen: list[int] = []
        store.coverReady.connect(
            lambda song_id, _pixmap: seen.append(int(song_id))
        )
        store.put(big_id, one)
        check("64 位歌曲 ID 不被截断", seen, [big_id])
        if created:
            app.quit()

    if failures:
        print(f"封面自检失败 {len(failures)} 项：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("封面自检全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(_selftest())
