"""Brand the initial HTML before the news app establishes its connection."""

from pathlib import Path
import re
import shutil

BRAND = "泰国中文社"
START_MARKER = "<!-- THAIS_LOADING_BRAND_START -->"
END_MARKER = "<!-- THAIS_LOADING_BRAND_END -->"
BRAND_HEAD = '''<!-- THAIS_LOADING_BRAND_START -->
    <meta name="application-name" content="泰国中文社" />
    <meta name="apple-mobile-web-app-title" content="泰国中文社" />
    <meta property="og:title" content="泰国中文社" />
    <meta name="google" content="notranslate" />
    <script id="thais-loading-title">
      (() => {
        const brand = "泰国中文社";
        const keepTitle = () => {
          if (document.title !== brand) document.title = brand;
        };
        keepTitle();
        new MutationObserver(keepTitle).observe(document.head, {
          childList: true, subtree: true, characterData: true
        });
      })();
    </script>
    <!-- THAIS_LOADING_BRAND_END -->'''


def brand_loading_html(source):
    """Only change the shell metadata; preserve bundle URLs and application UI."""
    source = re.sub(
        r"(?:\r?\n[ \t]*)?" + re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER),
        "", source, flags=re.S,
    )
    pattern = r"<title(?:\s[^>]*)?>.*?</title>"
    if len(re.findall(pattern, source, flags=re.I | re.S)) != 1:
        raise ValueError("Expected exactly one initial page title")
    source = re.sub(pattern, f"<title>{BRAND}</title>", source, count=1, flags=re.I | re.S)
    # A single marker block also makes repeat installations and upgrades safe.
    title = f"<title>{BRAND}</title>"
    source = source.replace(title, title + "\n    " + BRAND_HEAD, 1)
    # The app is Chinese. Declaring it as English makes Chinese-language
    # browsers machine-translate it; the translator replaces React's text
    # nodes and the next rerun crashes with "removeChild ... not a child".
    source = re.sub(r"<html\b[^>]*>", '<html lang="zh-CN" translate="no" class="notranslate">',
                    source, count=1)
    return source.replace(
        "You need to enable JavaScript to run this app.",
        "请启用 JavaScript 后使用泰国中文社。",
    )


def install_loading_branding():
    import streamlit

    index = Path(streamlit.__file__).resolve().parent / "static" / "index.html"
    original = index.read_text(encoding="utf-8")
    branded = brand_loading_html(original)
    if branded != original:
        backup = index.with_name("index.before-thais-branding.html")
        if not backup.exists():
            shutil.copy2(index, backup)
        temporary = index.with_name("index.thais-branding.tmp.html")
        temporary.write_text(branded, encoding="utf-8")
        shutil.copymode(index, temporary)
        temporary.replace(index)
    return index


if __name__ == "__main__":
    print("LOADING_BRAND_READY", install_loading_branding())
