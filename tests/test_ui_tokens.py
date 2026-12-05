"""设计令牌守卫：防止配色再次分裂成多套。

规则：
1. 除 tokens.css 外，任何 CSS 不得出现裸 hex 色值——颜色只能来自语义令牌。
2. 除 tokens.css 外，任何 CSS 不得声明 :root 自定义属性——全局令牌不允许被局部覆盖。
3. tokens.css 必须同时提供亮色与暗色两套语义令牌。
4. 每个页面必须最先加载 tokens.css，否则会拿到无定义的 var()。
"""

import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "battery_demo" / "static"
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
ROOT_BLOCK = re.compile(r":root[^{]*\{")
COMMENT = re.compile(r"/\*.*?\*/", re.S)
STYLESHEET = re.compile(r'href="(/static/[^"]+\.css)"')
REQUIRED_TOKENS = (
    "--canvas",
    "--surface",
    "--surface-2",
    "--ink",
    "--ink-strong",
    "--muted",
    "--line",
    "--line-strong",
    "--accent",
    "--accent-strong",
    "--accent-solid",
    "--accent-soft",
    "--ok",
    "--warn",
    "--danger",
    "--unknown",
    "--deep",
    "--chart-series-1",
    "--chart-series-2",
)
PAGES = ("index.html", "owner.html", "platform.html", "login.html")


def css_files():
    return sorted(STATIC.glob("*.css"))


def read(path):
    """读取 CSS 并剥离注释，避免注释里的关键字被当成规则。"""
    return COMMENT.sub("", path.read_text(encoding="utf-8"))


def test_no_raw_hex_outside_tokens():
    offenders = []
    for path in css_files():
        if path.name == "tokens.css":
            continue
        for number, line in enumerate(read(path).splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{number}")
    assert not offenders, "裸 hex 必须改用 tokens.css 语义令牌：" + ", ".join(offenders)


def test_no_root_custom_properties_outside_tokens():
    offenders = []
    for path in css_files():
        if path.name == "tokens.css":
            continue
        text = read(path)
        for match in ROOT_BLOCK.finditer(text):
            end = text.find("}", match.start())
            if "--" in text[match.start():end]:
                offenders.append(path.name)
    assert not offenders, "只有 tokens.css 可以声明全局令牌：" + ", ".join(sorted(set(offenders)))


def test_tokens_define_light_and_dark():
    text = read(STATIC / "tokens.css")
    assert ":root[data-theme=\"dark\"]" in text, "缺少暗色令牌覆盖"
    for name in REQUIRED_TOKENS:
        assert f"{name}:" in text, f"tokens.css 缺少令牌 {name}"


def test_pages_load_tokens_first():
    for name in PAGES:
        links = STYLESHEET.findall(read(STATIC / name))
        assert links, f"{name} 没有加载样式表"
        assert links[0] == "/static/tokens.css", f"{name} 必须最先加载 tokens.css，实际为 {links}"


def test_theme_runtime_present():
    assert (STATIC / "theme.js").is_file(), "缺少主题运行时"
    for name in PAGES:
        assert "/static/theme.js" in read(STATIC / name), f"{name} 未引入 theme.js"


def test_owner_and_login_icons_have_dimensions_without_css():
    for name in ("owner.html", "login.html"):
        for tag in re.findall(r"<svg\b[^>]*>", read(STATIC / name)):
            for size in ("width", "height"):
                assert re.search(rf'\s{size}="[1-9]\d*"', tag), f"{name} 图标缺少 {size}: {tag}"


# 允许内联样式的脚本：app.js 的 canvas 回退色、theme.js 的 theme-color。
# 其余脚本不得写死颜色，必须引用 tokens.css 的语义令牌。
JS_COLOR_ALLOWLIST = {"app.js", "theme.js"}


def test_scripts_do_not_hardcode_colors():
    offenders = []
    for path in sorted(STATIC.glob("*.js")):
        if path.name in JS_COLOR_ALLOWLIST:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if HEX.search(line):
                offenders.append(f"{path.name}:{number}")
    assert not offenders, "脚本内不得写死颜色，请改用 var(--token)：" + ", ".join(offenders)


def test_css_braces_balanced():
    """括号配平：批量改动 CSS 后最容易留下半截规则。"""
    offenders = []
    for path in css_files():
        text = read(path)
        if text.count("{") != text.count("}"):
            offenders.append(f"{path.name}({text.count('{')}/{text.count('}')})")
    assert not offenders, "CSS 花括号不配平：" + ", ".join(offenders)


def test_shared_feedback_channel():
    """反馈通道统一：员工后台与车主端共用 ui.js 的轻提示，并各自备好容器。

    车主端过去只有行内状态条，提交回执会被随后的刷新清掉；这条守卫防止退回各自一套。
    """
    for name in ("index.html", "owner.html"):
        html = (STATIC / name).read_text(encoding="utf-8")
        assert "/static/ui.js" in html, f"{name} 未引入 ui.js"
        assert "toast-stack" in html, f"{name} 缺少轻提示容器"
    for script in ("app.js", "owner.js"):
        text = (STATIC / script).read_text(encoding="utf-8")
        assert "showToast" in text, f"{script} 未接入共享轻提示"
