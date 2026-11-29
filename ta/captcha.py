# 滑块验证码缺口识别：找「白色描边」最大连通域（移植自 JS 版 solveOffset）
# 原版手写 PNG 解码 → 这里用 Pillow 直接拿像素，逻辑等价
import io
from PIL import Image


class CaptchaError(Exception):
    pass


def solve_offset(png_bytes: bytes) -> int:
    """返回拖拽距离 = 缺口左上角 x - 2（取最大连通域）"""
    return solve_candidates(png_bytes)[0]


def solve_candidates(png_bytes: bytes, top=3):
    """返回按连通域大小排序的候选缺口 x 列表（干扰拼图块时首个可能选错，逐个尝试）"""
    img = Image.open(io.BytesIO(png_bytes)).convert('RGB')
    w, h = img.size
    px = img.load()

    def is_white(x, y):
        r, g, b = px[x, y]
        return min(r, g, b) > 225 and (max(r, g, b) - min(r, g, b)) < 18

    seen = bytearray(w * h)
    comps = []  # (n, min_x, min_y)
    for y in range(h):
        for x in range(w):
            if seen[y * w + x] or not is_white(x, y):
                continue
            stack = [(x, y)]
            seen[y * w + x] = 1
            n = 0
            min_x = x
            min_y = y
            while stack:
                cx, cy = stack.pop()
                n += 1
                if cx < min_x:
                    min_x = cx
                if cy < min_y:
                    min_y = cy
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx] and is_white(nx, ny):
                            seen[ny * w + nx] = 1
                            stack.append((nx, ny))
            if n > 60:
                comps.append((n, min_x, min_y))
    comps.sort(reverse=True)
    if not comps:
        raise CaptchaError('滑块图未识别到缺口')
    return [max(0, c[1] - 2) for c in comps[:top]]
