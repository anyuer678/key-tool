# -*- coding: utf-8 -*-
"""key-tool 前端静态体检（零依赖，只用标准库）。

`app/static/index.html` 是这个仓库唯一的"前端"：单文件自包含（内联 <style> + <script>），
后端是 FastAPI（app/main.py）。单页工具最典型的隐患是**前后端接口改名后前端不报错**——
点一下没反应，日志里只有一条 404。所以这里把两边逐条对拍。

盯五件事：

1. **HTML 结构完整**：<!DOCTYPE html> + html/head/body 成对；
2. **<script>/<style> 标签闭合**，内联块非空；
3. **前端 fetch 的路径与后端路由对得上**（本仓库的重点）；
4. **无 console.log 残留**；
5. **密钥不落浏览器持久存储**：不许出现 localStorage / sessionStorage /
   document.cookie —— 明文 key 只允许"签发/轮换那一次"出现在 DOM 里，
   绝不能被写进 localStorage、URL 或日志。

跑法：
    python tests/test_static_ui.py
    python -m pytest tests/test_static_ui.py -q
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "app" / "static" / "index.html"
BACKEND = ROOT / "app" / "main.py"


def _read(path):
    return path.read_text(encoding="utf-8")


def _norm(path):
    """归一成可比形式：去查询串，路径参数/模板变量统一成 '*'，去尾部斜杠。"""
    path = path.split("?", 1)[0]
    path = re.sub(r"\$\{[^}]*\}", "*", path)      # 前端模板串 /keys/${id}/revoke
    path = re.sub(r"\{[^}]*\}", "*", path)        # FastAPI 路径参数 /keys/{key_id}/revoke
    path = re.sub(r"\*{2,}", "*", path)
    return path.rstrip("/") or "/"


def _segments(path):
    return [s for s in _norm(path).split("/") if s]


def _wildcard_match(front, back):
    """前端路径段逐段比对后端路径段（'*' 通配）。前端段数不多于后端。"""
    fb, bb = _segments(front), _segments(back)
    if len(fb) > len(bb):
        return False
    for i, seg in enumerate(fb):
        if seg == "*":
            continue
        if bb[i] != seg:
            return False
    return True


def _split_top(text, sep):
    """按顶层分隔符切分（尊重引号/模板串/括号）。"""
    parts, buf, depth, i = [], [], 0, 0
    while i < len(text):
        ch = text[i]
        if ch in "'\"`":
            quote = ch
            buf.append(ch)
            i += 1
            while i < len(text):
                buf.append(text[i])
                if text[i] == "\\":
                    i += 1
                    if i < len(text):
                        buf.append(text[i])
                        i += 1
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf))
    return parts


def _call_args(text, start):
    """取 start 处 '(' 开始的实参列表（返回 (args, end_index)）。"""
    i = text.index("(", start)
    depth, j = 0, i
    while j < len(text):
        ch = text[j]
        if ch in "'\"`":
            quote = ch
            j += 1
            while j < len(text):
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == quote:
                    break
                j += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return _split_top(text[i + 1:j], ","), j + 1
        j += 1
    return [], len(text)


def _path_from_expr(expr):
    """把实参表达式还原成"能静态看出来的路径"。

    '/providers/' + id + '/key'  ->  '/providers/*/key'
    '/keys/${id}/revoke'         ->  '/keys/*/revoke'
    path（变量）                 ->  None（静态看不出来，跳过）
    """
    expr = expr.strip()
    if not expr:
        return None
    parts = _split_top(expr, "+")
    if len(parts) == 1:
        only = parts[0].strip()
        if len(only) >= 2 and only[0] == only[-1] and only[0] in "'\"`":
            body = only[1:-1]
            if only[0] == "`":
                body = re.sub(r"\$\{[^}]*\}", "*", body)
            return body
        return None
    out = []
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        if len(piece) >= 2 and piece[0] == piece[-1] and piece[0] in "'\"`":
            body = piece[1:-1]
            if piece[0] == "`":
                body = re.sub(r"\$\{[^}]*\}", "*", body)
            out.append(body)
        else:
            out.append("*")
    return "".join(out)


def _frontend_paths(js):
    """前端真正发出去的路径集合。"""
    paths = set()
    for call in ("api", "fetch"):
        for m in re.finditer(r"\b%s\s*\(" % call, js):
            args, _ = _call_args(js, m.start())
            if not args:
                continue
            raw = _path_from_expr(args[0])
            if raw:
                paths.add(raw)
    return paths


def _backend_routes():
    """FastAPI 的 (method, path) 全集。"""
    py = _read(BACKEND)
    return set(re.findall(r'@app\.(get|post|put|delete|patch)\(\s*["\']([^"\']+)["\']', py))


class StaticUiTest(unittest.TestCase):

    def setUp(self):
        self.html = _read(HTML)
        self.js = "\n".join(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
                                       self.html, re.S | re.I))

    # ---------- 1. HTML 结构完整 ----------

    def test_html_structure_complete(self):
        self.assertTrue(self.html.lstrip().lower().startswith("<!doctype html>"),
                        "index.html 缺少 <!DOCTYPE html>")
        for tag in ("html", "head", "body"):
            self.assertRegex(self.html, r"<%s\b" % tag, "index.html 缺少 <%s>" % tag)
            self.assertRegex(self.html, r"</%s\s*>" % tag, "index.html 缺少 </%s>" % tag)
        self.assertEqual(len(re.findall(r"<html\b", self.html, re.I)), 1,
                         "<html> 只能有一个")

    # ---------- 2. script/style 标签闭合 ----------

    def test_script_and_style_tags_closed(self):
        for tag in ("script", "style"):
            opened = len(re.findall(r"<%s\b" % tag, self.html, re.I))
            closed = len(re.findall(r"</%s\s*>" % tag, self.html, re.I))
            self.assertEqual(opened, closed,
                             "<%s> 与 </%s> 数量不等：%d vs %d" % (tag, tag, opened, closed))
        blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", self.html, re.S | re.I)
        self.assertTrue(blocks, "index.html 里没有内联 <script>")
        for i, code in enumerate(blocks):
            self.assertTrue(code.strip(), "第 %d 段内联 <script> 是空的" % (i + 1))

    # ---------- 3. 前端路径 ↔ 后端路由（重点） ----------

    def test_frontend_paths_exist_in_backend(self):
        routes = _backend_routes()
        self.assertTrue(routes, "没从 app/main.py 解析出任何路由")
        backend = [_norm(p) for _, p in routes]
        paths = _frontend_paths(self.js)
        self.assertTrue(paths, "没从 index.html 解析出任何请求路径")

        missing = []
        for raw in sorted(paths):
            norm = _norm(raw)
            if any(_wildcard_match(norm, b) for b in backend):
                continue
            missing.append(raw)
        self.assertEqual(missing, [],
                         "index.html 调了后端没有的路径：%s（后端路由共 %d 条）"
                         % (missing, len(backend)))

    def test_static_files_mounted(self):
        """静态目录要真挂上，否则 index.html 自己都打不开。"""
        py = _read(BACKEND)
        self.assertIn("StaticFiles", py,
                      "app/main.py 没有挂 StaticFiles —— index.html 会 404")

    # ---------- 4. 无 console.log 残留 ----------

    def test_no_console_log(self):
        hits = re.findall(r"console\s*\.\s*(log|debug|info)\s*\(", self.js)
        self.assertEqual(hits, [],
                         "index.html 残留 console.%s —— 管理台不该留调试打印"
                         % (hits[0] if hits else "log"))

    # ---------- 5. 密钥不落浏览器持久存储 ----------

    def test_no_secret_persisted_in_browser(self):
        """明文 key 只允许出现在 DOM 里（签发/轮换那一次），不许进 localStorage / cookie。"""
        for pattern, label in (
            (r"localStorage", "localStorage"),
            (r"sessionStorage", "sessionStorage"),
            (r"document\s*\.\s*cookie", "document.cookie"),
        ):
            self.assertEqual(re.findall(pattern, self.js, re.I), [],
                             "index.html 用了 %s —— 明文 key 不该落浏览器持久存储" % label)

    def test_admin_token_read_from_input_each_request(self):
        """管理令牌每次请求现取自输入框（adminHeaders()），不该被缓存到别处。"""
        self.assertIn("adminHeaders", self.js, "找不到 adminHeaders() —— 管理鉴权头哪来的？")
        m = re.search(r"function\s+adminHeaders\s*\(\s*\)\s*\{(.*?)\}", self.js, re.S)
        self.assertIsNotNone(m, "找不到 adminHeaders() 的函数体")
        self.assertIn("adminToken", m.group(1),
                      "adminHeaders() 应现取 #adminToken 的值，而不是读缓存")
        self.assertNotIn("localStorage", m.group(1),
                         "adminHeaders() 不该从 localStorage 取管理令牌")


if __name__ == "__main__":
    unittest.main(verbosity=2)
