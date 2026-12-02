"""
render_rich_menu_assets.py
Renders high-definition, pixel-perfect 2500x843 Rich Menu images for:
- assets/richmenu_pto.png (Bot P'To)
- assets/richmenu_pm.png  (Bot P'M)
Uses Chrome Headless with Kanit typography and SVG vector icons.
"""

import os
import sys
import subprocess
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")

CHROME_CANDIDATES = [
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium-browser",
    "/usr/bin/chromium"
]

def find_browser():
    for c in CHROME_CANDIDATES:
        if os.path.exists(c):
            return c
    return None

def render_html_to_image(html_file, output_png):
    browser = find_browser()
    if not browser:
        raise RuntimeError("No Chrome/Chromium/Edge browser found for rendering!")

    abs_html = os.path.abspath(html_file)
    abs_out = os.path.abspath(output_png)
    file_url = "file:///" + abs_html.replace("\\", "/")

    cmd = [
        browser,
        "--headless",
        "--disable-gpu",
        "--hide-scrollbars",
        "--virtual-time-budget=3000",
        "--window-size=2500,843",
        f"--screenshot={abs_out}",
        file_url
    ]
    subprocess.run(cmd, check=True)

    # Ensure dimensions and optimize with PIL
    if os.path.exists(abs_out):
        with Image.open(abs_out) as im:
            if im.size != (2500, 843):
                im = im.crop((0, 0, 2500, 843))
            # Save compressed PNG
            im.save(abs_out, "PNG", optimize=True)
            size_kb = os.path.getsize(abs_out) / 1024
            print(f"[OK] Rendered {os.path.basename(output_png)}: 2500x843 ({size_kb:.1f} KB)")
        return abs_out
    else:
        raise FileNotFoundError(f"Failed to generate {output_png}")

def render_all():
    pto_html = os.path.join(ASSETS_DIR, "richmenu_pto_template.html")
    pto_png = os.path.join(ASSETS_DIR, "richmenu_pto.png")
    pm_html = os.path.join(ASSETS_DIR, "richmenu_pm_template.html")
    pm_png = os.path.join(ASSETS_DIR, "richmenu_pm.png")

    print("[*] Rendering Bot P'To Rich Menu...")
    render_html_to_image(pto_html, pto_png)

    print("[*] Rendering Bot P'M Rich Menu...")
    render_html_to_image(pm_html, pm_png)
    print("[SUCCESS] Both Rich Menu images rendered and verified!")

if __name__ == "__main__":
    render_all()
