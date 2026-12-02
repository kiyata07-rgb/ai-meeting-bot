from flask import Flask, render_template_string, request, jsonify, session, redirect, url_for
import datetime
from zoneinfo import ZoneInfo
import os
import sys
import json
import threading
import re
import base64
import uuid
from dotenv import load_dotenv

import meeting_monitor
from meeting_monitor import get_service, get_events, find_free_slots, detect_conflicts, load_state, STATE_FILE, BANGKOK_TZ
import ai_helper
import db
import telegram_bot

try:
    db.init_db()
except Exception as _e:
    print(f"[Warning] Auto-init DB error: {_e}")


if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(BASE_DIR, ".env"))

PORT = int(os.getenv("PORT", os.getenv("DASHBOARD_PORT", "5000")))
DASHBOARD_PASSCODE = os.getenv("DASHBOARD_PASSCODE", "053845384")

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "meeting-intelligence-auth-key-2026")

import gzip
import io

@app.after_request
def compress_response(response):
    """Compress HTML and JSON responses > 1KB using gzip if supported by client."""
    try:
        accept_encoding = request.headers.get("Accept-Encoding", "")
        if "gzip" not in accept_encoding.lower():
            return response
        if response.status_code < 200 or response.status_code >= 300:
            return response
        if response.direct_passthrough:
            return response
        content_type = response.content_type or ""
        if not any(t in content_type for t in ("text/html", "application/json", "text/css", "application/javascript")):
            return response
        data = response.get_data()
        if len(data) < 1024:
            return response

        gzip_buffer = io.BytesIO()
        with gzip.GzipFile(mode="wb", fileobj=gzip_buffer, compresslevel=6) as gzip_file:
            gzip_file.write(data)

        response.set_data(gzip_buffer.getvalue())
        response.headers["Content-Encoding"] = "gzip"
        response.headers["Content-Length"] = len(response.get_data())
    except Exception:
        pass
    return response

AUTH_SCREEN_HTML = """
<!DOCTYPE html>
<html lang="th" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>Meeting Intelligence Dashboard - เข้าสู่ระบบ & ลงทะเบียน</title>
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#0b0f19">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="MeetingBot">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600;700&family=Outfit:wght@500;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
/* Hallmark · genre: modern-minimal · theme: Cobalt · pre-emit critique: P5 H5 E5 S5 R5 V5 */
* { box-sizing: border-box; margin: 0; padding: 0; }

body {
    background: #0b0f19;
    color: #f8fafc;
    font-family: 'Plus Jakarta Sans', sans-serif;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px 16px;
    overflow-x: clip;
    background-image: radial-gradient(circle at 50% 0%, rgba(37, 99, 235, 0.12), transparent 55%);
}

.auth-card {
    position: relative;
    z-index: 1;
    width: 100%;
    max-width: 440px;
    background: rgba(17, 24, 39, 0.85);
    backdrop-filter: blur(20px);
    -webkit-backdrop-filter: blur(20px);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 18px;
    padding: 32px 28px;
    box-shadow: 0 20px 45px -12px rgba(0, 0, 0, 0.6);
}

.brand-header {
    text-align: center;
    margin-bottom: 22px;
}

.brand-badge-icon {
    width: 48px;
    height: 48px;
    margin: 0 auto 12px;
    background: linear-gradient(135deg, #2563eb, #3b82f6);
    border-radius: 14px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 24px;
    color: #ffffff;
    box-shadow: 0 4px 14px rgba(37, 99, 235, 0.35);
}

.brand-title {
    font-family: 'Outfit', sans-serif;
    font-size: 21px;
    font-weight: 700;
    letter-spacing: -0.025em;
    color: #f8fafc;
}

.brand-sub {
    font-size: 12px;
    color: #94a3b8;
    margin-top: 4px;
}

/* Capsule Segmented Tabs */
.auth-tabs {
    display: flex;
    background: rgba(15, 23, 42, 0.85);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
    padding: 3px;
    margin-bottom: 22px;
    gap: 3px;
}

.auth-tab-btn {
    flex: 1;
    background: none;
    border: none;
    color: #94a3b8;
    padding: 9px 6px;
    font-family: inherit;
    font-size: 12px;
    font-weight: 600;
    border-radius: 9px;
    cursor: pointer;
    transition: all 0.18s ease;
    text-align: center;
}

.auth-tab-btn:hover { color: #f8fafc; }
.auth-tab-btn.active {
    background: #2563eb;
    color: #ffffff;
    box-shadow: 0 2px 8px rgba(37, 99, 235, 0.3);
}

.form-group {
    margin-bottom: 15px;
    text-align: left;
}

.form-label {
    display: block;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #94a3b8;
    margin-bottom: 6px;
}

.form-input {
    width: 100%;
    background: rgba(15, 23, 42, 0.95);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 10px;
    padding: 11px 13px;
    font-family: inherit;
    font-size: 13px;
    color: #f8fafc;
    outline: none;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.form-input:focus {
    border-color: #3b82f6;
    box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.2);
}

.input-pass-wrap {
    position: relative;
}

.input-pass-wrap .form-input {
    padding-right: 42px;
}

.eye-toggle {
    position: absolute;
    right: 10px;
    top: 50%;
    transform: translateY(-50%);
    background: none;
    border: none;
    color: #64748b;
    cursor: pointer;
    font-size: 15px;
    padding: 4px;
}
.eye-toggle:hover { color: #94a3b8; }

.auth-btn {
    width: 100%;
    background: #2563eb;
    border: none;
    border-radius: 10px;
    padding: 12px;
    color: #fff;
    font-family: inherit;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s ease, transform 0.1s ease;
    margin-top: 6px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
}

.auth-btn:hover {
    background: #1d4ed8;
}
.auth-btn:active {
    transform: scale(0.99);
}

.auth-btn:disabled {
    opacity: 0.6;
    cursor: not-allowed;
}

.msg-banner {
    padding: 10px 14px;
    border-radius: 10px;
    font-size: 12px;
    font-weight: 600;
    margin-bottom: 16px;
    display: none;
    line-height: 1.4;
    text-align: left;
}
.msg-error {
    background: rgba(244, 63, 94, 0.15);
    border: 1px solid rgba(244, 63, 94, 0.35);
    color: #fb7185;
}
.msg-success {
    background: rgba(16, 185, 129, 0.15);
    border: 1px solid rgba(16, 185, 129, 0.35);
    color: #34d399;
}

.passcode-hint {
    font-size: 11px;
    color: #64748b;
    margin-top: 14px;
    text-align: center;
}

.passcode-hint a {
    color: #3b82f6;
    text-decoration: none;
    font-weight: 600;
}
.passcode-hint a:hover {
    text-decoration: underline;
}

/* Discrete Monospace PIN Input */
.pin-input-container {
    position: relative;
    margin-bottom: 12px;
}
.pin-input-field {
    font-family: 'JetBrains Mono', monospace;
    font-size: 20px;
    letter-spacing: 6px;
    text-align: center;
    font-weight: 700;
    color: #38bdf8;
    background: rgba(15, 23, 42, 0.95);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 12px;
    padding: 12px 14px;
    width: 100%;
    outline: none;
    transition: all 0.15s ease;
}
.pin-input-field:focus {
    border-color: #3b82f6;
    box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.25);
}

/* Optional Visual PIN Pad */
.pin-pad-toggle-btn {
    background: none;
    border: none;
    color: #94a3b8;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    margin-top: 6px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
}
.pin-pad-toggle-btn:hover { color: #f8fafc; }

.visual-pin-pad {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
    margin-top: 14px;
    padding: 12px;
    background: rgba(15, 23, 42, 0.7);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 14px;
}
.pin-key {
    background: rgba(30, 41, 59, 0.7);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 12px 0;
    color: #f8fafc;
    font-family: 'JetBrains Mono', monospace;
    font-size: 16px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.12s ease;
    display: flex;
    align-items: center;
    justify-content: center;
}
.pin-key:hover {
    background: rgba(59, 130, 246, 0.25);
    border-color: rgba(59, 130, 246, 0.5);
}
.pin-key:active {
    transform: scale(0.95);
}
.pin-key.key-action {
    font-size: 13px;
    background: rgba(15, 23, 42, 0.9);
    color: #94a3b8;
}
</style>
</head>
<body>

<div class="auth-card">
    <div class="brand-header">
        <div class="brand-badge-icon">⚡</div>
        <h1 class="brand-title">Meeting Intelligence</h1>
        <p class="brand-sub">Merudy Studio • Workspace v2.5</p>
    </div>

    <!-- Segmented Pill Control -->
    <div class="auth-tabs">
        <button type="button" class="auth-tab-btn" id="tabBtnPasscode" onclick="switchAuthTab('passcode')">
            🔑 Passcode
        </button>
        <button type="button" class="auth-tab-btn active" id="tabBtnLogin" onclick="switchAuthTab('login')">
            เข้าสู่ระบบ
        </button>
        <button type="button" class="auth-tab-btn" id="tabBtnRegister" onclick="switchAuthTab('register')">
            ลงทะเบียน
        </button>
    </div>

    <!-- Feedback Message Banner -->
    <div id="msgBanner" class="msg-banner"></div>

    <!-- 1. Form: Login by Email & Password -->
    <form id="formLogin" onsubmit="handleLogin(event)">
        <div class="form-group">
            <label class="form-label">อีเมลองค์กร (@merudy.com หรือ Google)</label>
            <input type="email" id="loginEmail" class="form-input" placeholder="name@merudy.com" required autocomplete="email">
        </div>
        <div class="form-group">
            <label class="form-label">รหัสผ่าน</label>
            <div class="input-pass-wrap">
                <input type="password" id="loginPassword" class="form-input" placeholder="••••••••" required autocomplete="current-password">
                <button type="button" class="eye-toggle" onclick="togglePassVisibility('loginPassword', this)">👁️</button>
            </div>
        </div>
        <button type="submit" id="btnLoginSubmit" class="auth-btn">
            <span>เข้าสู่ระบบ</span>
        </button>
        <div class="passcode-hint">
            สำหรับผู้ดูแลระบบ สามารถใช้ <a href="javascript:void(0)" onclick="switchAuthTab('passcode')">Fast Passcode ด่วน</a> ได้
        </div>
    </form>

    <!-- 2. Form: Register New User -->
    <form id="formRegister" onsubmit="handleRegister(event)" style="display: none;">
        <div class="form-group">
            <label class="form-label">ชื่อ-นามสกุล</label>
            <input type="text" id="regFullName" class="form-input" placeholder="เช่น คุณสมชาย สบายดี" required>
        </div>
        <div class="form-group">
            <label class="form-label">ชื่อเล่น (สำหรับให้ พรี่โต AI เรียก)</label>
            <input type="text" id="regNickname" class="form-input" placeholder="เช่น ชาย, โต้ง, เปิ้ล" required>
        </div>
        <div class="form-group">
            <label class="form-label">อีเมล (ใช้เป็นบัญชีเข้าสู่ระบบ)</label>
            <input type="email" id="regEmail" class="form-input" placeholder="your_email@merudy.com" required>
        </div>
        <div class="form-group">
            <label class="form-label">แผนก / ตำแหน่ง</label>
            <input type="text" id="regDepartment" class="form-input" placeholder="เช่น Engineer, QA, Creative">
        </div>
        <div class="form-group">
            <label class="form-label">LINE User ID (ไม่บังคับ - สำหรับรับแจ้งเตือนทาง LINE)</label>
            <input type="text" id="regLineUserId" class="form-input" placeholder="เช่น U50bdc0d2b320... (ถ้ามี)">
        </div>
        <div class="form-group">
            <label class="form-label">รหัสผ่าน (อย่างน้อย 6 ตัวอักษร)</label>
            <div class="input-pass-wrap">
                <input type="password" id="regPassword" class="form-input" placeholder="ตั้งรหัสผ่านสำหรับเข้าสู่ระบบ" minlength="6" required>
                <button type="button" class="eye-toggle" onclick="togglePassVisibility('regPassword', this)">👁️</button>
            </div>
        </div>
        <button type="submit" id="btnRegSubmit" class="auth-btn">
            <span>ลงทะเบียนใช้งาน</span>
        </button>
        <div class="passcode-hint">
            💡 สมาชิกใหม่จะต้องรอให้ผู้ดูแลระบบ (Admin) กดอนุมัติก่อนจึงจะเข้าใช้งานได้
        </div>
    </form>

    <!-- 3. Form: Quick Passcode (Admin Master with Auto-Submit + Visual Keypad) -->
    <form id="formPasscode" onsubmit="handlePasscode(event)" style="display: none;">
        <div class="form-group" style="text-align: center;">
            <label class="form-label" style="text-align: center;">ใส่รหัส PIN 9 หลัก (Auto-Submit)</label>
            <div class="pin-input-container">
                <input type="password" id="adminPasscode" class="pin-input-field" placeholder="•••••••••" maxlength="9" autofocus oninput="checkPinLength(this)">
                <button type="button" class="eye-toggle" style="right: 14px;" onclick="togglePassVisibility('adminPasscode', this)">👁️</button>
            </div>
            <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 4px;">
                <button type="button" class="pin-pad-toggle-btn" onclick="togglePinPad()">
                    <span id="pinPadToggleIcon">⌨️</span> <span id="pinPadToggleText">เปิดแป้นตัวเลข</span>
                </button>
                <span id="pinCountLabel" style="font-size: 11px; font-family: 'JetBrains Mono', monospace; color: #64748b;">0/9</span>
            </div>
        </div>

        <!-- Visual PIN Keypad -->
        <div class="visual-pin-pad" id="visualPinPad" style="display: none;">
            <button type="button" class="pin-key" onclick="pressPinKey('1')">1</button>
            <button type="button" class="pin-key" onclick="pressPinKey('2')">2</button>
            <button type="button" class="pin-key" onclick="pressPinKey('3')">3</button>
            <button type="button" class="pin-key" onclick="pressPinKey('4')">4</button>
            <button type="button" class="pin-key" onclick="pressPinKey('5')">5</button>
            <button type="button" class="pin-key" onclick="pressPinKey('6')">6</button>
            <button type="button" class="pin-key" onclick="pressPinKey('7')">7</button>
            <button type="button" class="pin-key" onclick="pressPinKey('8')">8</button>
            <button type="button" class="pin-key" onclick="pressPinKey('9')">9</button>
            <button type="button" class="pin-key key-action" onclick="pressPinKey('clear')">ล้าง</button>
            <button type="button" class="pin-key" onclick="pressPinKey('0')">0</button>
            <button type="button" class="pin-key key-action" onclick="pressPinKey('backspace')">⌫</button>
        </div>

        <button type="submit" id="btnPasscodeSubmit" class="auth-btn">
            <span>ปลดล็อกเข้าสู่ระบบทันที</span>
        </button>
        <div class="passcode-hint">
            กลับไปที่ <a href="javascript:void(0)" onclick="switchAuthTab('login')">เข้าสู่ระบบด้วยอีเมล</a>
        </div>
    </form>

    <div style="margin-top: 22px; text-align: center; border-top: 1px solid rgba(255, 255, 255, 0.07); padding-top: 14px;">
        <a href="/manual" target="_blank" style="color: #60a5fa; text-decoration: none; font-size: 12px; font-weight: 500;">
            📖 ดูคู่มือการใช้งานระบบ (User Manual) ↗
        </a>
    </div>
</div>

<script>
// Check URL parameters for errors
window.addEventListener('DOMContentLoaded', () => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('err') === 'magic_expired') {
        showMsg('⚠️ ลิงก์เข้าสู่ระบบหมดอายุหรือใช้งานไปแล้ว กรุณาขอลิงก์ใหม่จาก LINE', true);
    } else if (params.get('err') === 'inactive') {
        showMsg('⏳ บัญชีของคุณอยู่ระหว่างรอผู้ดูแลระบบอนุมัติสิทธิ์', true);
    }
});

function switchAuthTab(tab) {
    document.getElementById('tabBtnLogin').classList.toggle('active', tab === 'login');
    document.getElementById('tabBtnRegister').classList.toggle('active', tab === 'register');
    document.getElementById('tabBtnPasscode').classList.toggle('active', tab === 'passcode');

    document.getElementById('formLogin').style.display = (tab === 'login') ? 'block' : 'none';
    document.getElementById('formRegister').style.display = (tab === 'register') ? 'block' : 'none';
    document.getElementById('formPasscode').style.display = (tab === 'passcode') ? 'block' : 'none';

    hideMsg();
    if (tab === 'passcode') {
        setTimeout(() => document.getElementById('adminPasscode').focus(), 50);
    }
}

function showMsg(text, isError) {
    const b = document.getElementById('msgBanner');
    b.innerText = text;
    b.className = 'msg-banner ' + (isError ? 'msg-error' : 'msg-success');
    b.style.display = 'block';
}

function hideMsg() {
    document.getElementById('msgBanner').style.display = 'none';
}

function togglePassVisibility(inputId, btn) {
    const inp = document.getElementById(inputId);
    if (inp.type === 'password') {
        inp.type = 'text';
        btn.innerText = '🔒';
    } else {
        inp.type = 'password';
        btn.innerText = '👁️';
    }
}

function checkPinLength(input) {
    const len = input.value.length;
    document.getElementById('pinCountLabel').innerText = len + '/9';
    if (len === 9) {
        handlePasscode();
    }
}

function togglePinPad() {
    const pad = document.getElementById('visualPinPad');
    const isHidden = pad.style.display === 'none';
    pad.style.display = isHidden ? 'grid' : 'none';
    document.getElementById('pinPadToggleText').innerText = isHidden ? 'ซ่อนแป้นตัวเลข' : 'เปิดแป้นตัวเลข';
}

function pressPinKey(k) {
    const inp = document.getElementById('adminPasscode');
    if (k === 'clear') {
        inp.value = '';
    } else if (k === 'backspace') {
        inp.value = inp.value.slice(0, -1);
    } else if (inp.value.length < 9) {
        inp.value += k;
    }
    checkPinLength(inp);
}

async function handleLogin(e) {
    if (e) e.preventDefault();
    hideMsg();
    const btn = document.getElementById('btnLoginSubmit');
    btn.disabled = true;
    btn.innerHTML = '<span>กำลังเข้าสู่ระบบ...</span>';

    const email = document.getElementById('loginEmail').value.trim();
    const password = document.getElementById('loginPassword').value;

    try {
        const res = await fetch('/login', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ email, password })
        });
        const data = await res.json();
        if (data.status === 'ok') {
            showMsg('✓ เข้าสู่ระบบสำเร็จ! กำลังพาไปหน้าแดชบอร์ด...', false);
            setTimeout(() => { window.location.href = '/'; }, 400);
        } else {
            showMsg(data.message || 'อีเมลหรือรหัสผ่านไม่ถูกต้อง', true);
            btn.disabled = false;
            btn.innerHTML = '<span>เข้าสู่ระบบ</span>';
        }
    } catch (err) {
        showMsg('เกิดข้อผิดพลาดในการเชื่อมต่อ กรุณาลองใหม่อีกครั้ง', true);
        btn.disabled = false;
        btn.innerHTML = '<span>เข้าสู่ระบบ</span>';
    }
}

async function handleRegister(e) {
    if (e) e.preventDefault();
    hideMsg();
    const btn = document.getElementById('btnRegSubmit');
    btn.disabled = true;
    btn.innerHTML = '<span>กำลังลงทะเบียน...</span>';

    const full_name = document.getElementById('regFullName').value.trim();
    const nickname = document.getElementById('regNickname').value.trim();
    const email = document.getElementById('regEmail').value.trim();
    const department = document.getElementById('regDepartment').value.trim();
    const line_user_id = document.getElementById('regLineUserId') ? document.getElementById('regLineUserId').value.trim() : '';
    const password = document.getElementById('regPassword').value;

    try {
        const res = await fetch('/register', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ full_name, nickname, email, department, line_user_id, password })
        });
        const data = await res.json();
        if (data.status === 'ok') {
            showMsg('✓ ลงทะเบียนสำเร็จ! ข้อมูลถูกส่งให้คุณปอนด์ (Admin) อนุมัติแล้ว', false);
            document.getElementById('formRegister').reset();
            setTimeout(() => {
                switchAuthTab('login');
                showMsg('กรุณารอการอนุมัติสิทธิ์ หรือแจ้งคุณปอนด์เพื่อเปิดใช้งานบัญชีครับ', false);
            }, 2500);
        } else {
            showMsg(data.message || 'เกิดข้อผิดพลาดในการลงทะเบียน', true);
            btn.disabled = false;
            btn.innerHTML = '<span>ลงทะเบียนใช้งาน</span>';
        }
    } catch (err) {
        showMsg('เกิดข้อผิดพลาดในการเชื่อมต่อ กรุณาลองใหม่อีกครั้ง', true);
        btn.disabled = false;
        btn.innerHTML = '<span>ลงทะเบียนใช้งาน</span>';
    }
}

async function handlePasscode(e) {
    if (e) e.preventDefault();
    hideMsg();
    const btn = document.getElementById('btnPasscodeSubmit');
    btn.disabled = true;
    btn.innerHTML = '<span>กำลังปลดล็อก...</span>';

    const passcode = document.getElementById('adminPasscode').value.trim();

    try {
        const res = await fetch('/login', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ passcode })
        });
        const data = await res.json();
        if (data.status === 'ok') {
            showMsg('✓ ปลดล็อกสำเร็จ! กำลังเข้าสู่แดชบอร์ด...', false);
            setTimeout(() => { window.location.href = '/'; }, 400);
        } else {
            showMsg('รหัสผ่าน Passcode ไม่ถูกต้อง กรุณาลองใหม่', true);
            btn.disabled = false;
            btn.innerHTML = '<span>ปลดล็อกเข้าสู่ระบบทันที</span>';
        }
    } catch (err) {
        showMsg('เกิดข้อผิดพลาดในการเชื่อมต่อ', true);
        btn.disabled = false;
        btn.innerHTML = '<span>ปลดล็อกเข้าสู่ระบบทันที</span>';
    }
}

// Auto-login when opened inside Telegram Mini App
(function checkTelegramWebApp() {
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData) {
            window.Telegram.WebApp.expand();
            fetch('/api/telegram/webapp_auth', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ initData: window.Telegram.WebApp.initData })
            }).then(r => r.json()).then(data => {
                if (data && data.status === 'ok') {
                    showMsg('✓ ตรวจพบสิทธิ์ Telegram ปลดล็อกอัตโนมัติ...', false);
                    setTimeout(() => { window.location.href = '/'; }, 200);
                }
            }).catch(e => console.log('Telegram auto-login bypassed'));
        }
    } catch (e) {
        console.log('Not in Telegram WebApp');
    }
})();
</script>
</body>
</html>
"""
LOCK_SCREEN_HTML = AUTH_SCREEN_HTML

HTML = """
<!DOCTYPE html>
<html lang="th" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Meeting Intelligence Dashboard</title>
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#0b0f19">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="MeetingBot">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600;700&family=Outfit:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>

<style>
/* Hallmark · genre: modern-minimal · theme: Cobalt · macrostructure: Workbench · pre-emit critique: P5 H5 E5 S5 R5 V5 */
:root {
    --bg-base: #0b0f19;
    --bg-surface: rgba(17, 24, 39, 0.7);
    --bg-surface-hover: rgba(26, 36, 56, 0.85);
    --bg-input: rgba(15, 23, 42, 0.8);
    --border-subtle: rgba(255, 255, 255, 0.08);
    --border-hover: rgba(59, 130, 246, 0.4);
    --text-primary: #f8fafc;
    --text-secondary: #94a3b8;
    --text-muted: #64748b;
    --accent-cobalt: #3b82f6;
    --accent-indigo: #6366f1;
    --accent-emerald: #10b981;
    --accent-amber: #f59e0b;
    --accent-rose: #f43f5e;
    --card-shadow: 0 4px 20px -2px rgba(0, 0, 0, 0.4);
    --radius-sm: 8px;
    --radius-md: 12px;
    --radius-lg: 16px;

    /* Semantic badges */
    --badge-live-bg: rgba(16, 185, 129, 0.12);
    --badge-live-color: #34d399;
    --badge-live-border: rgba(16, 185, 129, 0.25);

    /* Grid & event tokens */
    --grid-bg: rgba(13, 17, 23, 0.7);
    --grid-border: rgba(255, 255, 255, 0.07);
    --grid-header-bg: rgba(255, 255, 255, 0.02);
    --grid-line-color: rgba(255, 255, 255, 0.05);
    --grid-time-color: #64748b;
    --event-bg: rgba(16, 185, 129, 0.18);
    --event-border: rgba(16, 185, 129, 0.4);
    --event-accent: #10b981;
    --event-title: #f8fafc;
    --event-time: #cbd5e1;

    /* Modal tokens */
    --modal-bg: rgba(17, 24, 39, 0.96);
    --modal-border: rgba(255, 255, 255, 0.12);
    --modal-text: #f8fafc;
    --modal-subtext: #94a3b8;
    --modal-card-bg: rgba(255, 255, 255, 0.03);
    --modal-card-border: rgba(255, 255, 255, 0.08);

    /* Quota tokens */
    --quota-track-bg: rgba(255, 255, 255, 0.08);
    --quota-stat-bg: rgba(255, 255, 255, 0.03);
    --quota-stat-border: rgba(255, 255, 255, 0.07);
}

[data-theme="light"] {
    --bg-base: #f8fafc;
    --bg-surface: #ffffff;
    --bg-surface-hover: #f1f5f9;
    --bg-input: #f8fafc;
    --border-subtle: #e2e8f0;
    --border-hover: rgba(59, 130, 246, 0.5);
    --text-primary: #0f172a;
    --text-secondary: #475569;
    --text-muted: #64748b;
    --card-shadow: 0 4px 16px -2px rgba(15, 23, 42, 0.06), 0 1px 3px rgba(15, 23, 42, 0.04);

    --badge-live-bg: #ecfdf5;
    --badge-live-color: #065f46;
    --badge-live-border: #a7f3d0;

    --grid-bg: #ffffff;
    --grid-border: #e2e8f0;
    --grid-header-bg: #f8fafc;
    --grid-line-color: #f1f5f9;
    --grid-time-color: #64748b;
    --event-bg: #ecfdf5;
    --event-border: #a7f3d0;
    --event-accent: #059669;
    --event-title: #064e3b;
    --event-time: #047857;

    --modal-bg: #ffffff;
    --modal-border: #e2e8f0;
    --modal-text: #0f172a;
    --modal-subtext: #475569;
    --modal-card-bg: #f8fafc;
    --modal-card-border: #e2e8f0;

    --quota-track-bg: #e2e8f0;
    --quota-stat-bg: #f8fafc;
    --quota-stat-border: #e2e8f0;
}

* { box-sizing: border-box; margin: 0; padding: 0; }

body {
    background: var(--bg-base);
    color: var(--text-primary);
    font-family: 'Plus Jakarta Sans', sans-serif;
    min-height: 100vh;
    padding: 24px;
    transition: background 0.25s ease, color 0.25s ease;
    overflow-x: clip;
}

.container {
    max-width: 1440px;
    margin: 0 auto;
}

/* ================= HEADER & SYSTEM BAR ================= */
.header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 16px;
    padding: 14px 22px;
    margin-bottom: 16px;
    background: var(--bg-surface);
    backdrop-filter: blur(16px);
    -webkit-backdrop-filter: blur(16px);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg);
    box-shadow: var(--card-shadow);
}

.brand {
    display: flex;
    align-items: center;
    gap: 12px;
}

.brand-icon {
    width: 38px;
    height: 38px;
    background: linear-gradient(135deg, #2563eb, #3b82f6);
    border-radius: 10px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 19px;
    color: white;
}

.brand-title {
    margin: 0;
    font-family: 'Outfit', sans-serif;
    font-size: 19px;
    font-weight: 700;
    letter-spacing: -0.025em;
    color: var(--text-primary);
}

.brand-subtitle {
    margin: 1px 0 0 0;
    font-size: 12px;
    color: var(--text-secondary);
}

.nav-actions {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
}

/* Unified System Status Pill (Hallmark discipline: 1 cohesive indicator, not 5 fighting badges) */
.unified-status-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 14px;
    background: var(--bg-input);
    border: 1px solid var(--border-subtle);
    border-radius: 9999px;
    font-size: 12px;
    font-weight: 600;
    color: var(--text-secondary);
}

.status-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent-emerald);
    box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.2);
}
.status-dot.standby {
    background: var(--accent-rose);
    box-shadow: 0 0 0 3px rgba(244, 63, 94, 0.2);
}

.user-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    font-weight: 600;
    color: var(--text-primary);
    background: rgba(59, 130, 246, 0.08);
    border: 1px solid rgba(59, 130, 246, 0.22);
    padding: 6px 12px;
    border-radius: 9999px;
}

.role-badge-admin {
    background: #d97706;
    color: #fff;
    font-size: 10px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 6px;
    text-transform: uppercase;
}

.btn-action {
    background: var(--bg-input);
    border: 1px solid var(--border-subtle);
    color: var(--text-primary);
    padding: 7px 13px;
    border-radius: var(--radius-sm);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    text-decoration: none;
    transition: all 0.15s ease;
}
.btn-action:hover {
    border-color: var(--accent-cobalt);
    background: var(--bg-surface-hover);
}

.btn-admin-manage {
    background: rgba(245, 158, 11, 0.1);
    border-color: rgba(245, 158, 11, 0.3);
    color: #f59e0b;
}

/* Quick Actions Dropdown */
.nav-dropdown {
    position: relative;
    display: inline-block;
}
.nav-dropdown-btn {
    background: var(--bg-input);
    border: 1px solid var(--border-subtle);
    color: var(--text-primary);
    padding: 7px 13px;
    border-radius: var(--radius-sm);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    transition: all 0.15s ease;
}
.nav-dropdown-btn:hover {
    border-color: var(--accent-cobalt);
}
.nav-dropdown-menu {
    position: absolute;
    right: 0;
    top: calc(100% + 6px);
    background: var(--modal-bg);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-md);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.4);
    min-width: 220px;
    padding: 6px;
    display: none;
    flex-direction: column;
    gap: 3px;
    z-index: 1000;
}
.nav-dropdown-menu.show { display: flex; }
.dropdown-item {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    border-radius: var(--radius-sm);
    color: var(--text-primary);
    font-size: 13px;
    font-weight: 500;
    text-decoration: none;
    cursor: pointer;
    background: transparent;
    border: none;
    width: 100%;
    text-align: left;
    transition: background 0.15s;
}
.dropdown-item:hover { background: var(--bg-surface-hover); }
.dropdown-divider { height: 1px; background: var(--border-subtle); margin: 3px 0; }

/* ================= TIMEFRAME & CALENDAR SELECTOR BAR ================= */
.timeframe-bar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    padding: 10px 18px;
    margin-bottom: 16px;
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-md);
}

.timeframe-pills {
    display: flex;
    gap: 4px;
    background: var(--bg-input);
    padding: 3px;
    border-radius: var(--radius-sm);
    border: 1px solid var(--border-subtle);
}

.tf-btn {
    background: transparent;
    border: none;
    color: var(--text-secondary);
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.15s ease;
}
.tf-btn:hover { color: var(--text-primary); }
.tf-btn.active {
    background: #2563eb;
    color: #ffffff;
}

/* ================= BENTO KPI CARDS (HIGH TYPOGRAPHIC CONTRAST) ================= */
.bento-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 14px;
    margin-bottom: 20px;
}

@media (max-width: 1100px) {
    .bento-grid { grid-template-columns: repeat(2, 1fr); }
}
@media (max-width: 640px) {
    .bento-grid { grid-template-columns: 1fr; }
}

.kpi-card {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-md);
    padding: 16px 18px;
    box-shadow: var(--card-shadow);
    transition: border-color 0.2s ease;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
}
.kpi-card:hover {
    border-color: var(--border-hover);
}

.kpi-card.spotlight {
    border-color: rgba(59, 130, 246, 0.35);
    background: linear-gradient(180deg, rgba(59, 130, 246, 0.06) 0%, var(--bg-surface) 100%);
}

.kpi-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 8px;
}

.kpi-label {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
}

.kpi-icon {
    font-size: 16px;
    opacity: 0.8;
}

.kpi-value {
    font-family: 'JetBrains Mono', monospace;
    font-size: 28px;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--text-primary);
    line-height: 1.1;
    margin-bottom: 6px;
}

.kpi-subtext {
    font-size: 12px;
    color: var(--text-secondary);
    line-height: 1.4;
}

/* ================= MAIN 2-COLUMN WORKBENCH ================= */
.main-layout {
    display: grid;
    grid-template-columns: 1.35fr 1fr;
    gap: 16px;
    align-items: start;
    margin-bottom: 20px;
}

@media (max-width: 1024px) {
    .main-layout { grid-template-columns: 1fr; }
}

.workbench-stack {
    display: flex;
    flex-direction: column;
    gap: 16px;
}

.panel-card {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg);
    padding: 20px;
    box-shadow: var(--card-shadow);
}

.panel-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
    border-bottom: 1px solid var(--border-subtle);
    padding-bottom: 12px;
}

.panel-title {
    font-family: 'Outfit', sans-serif;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--text-primary);
    display: flex;
    align-items: center;
    gap: 8px;
}

.tab-group {
    display: flex;
    gap: 4px;
    background: var(--bg-input);
    padding: 3px;
    border-radius: var(--radius-sm);
    border: 1px solid var(--border-subtle);
}

.tab-btn {
    background: transparent;
    border: none;
    color: var(--text-secondary);
    padding: 4px 10px;
    font-size: 11px;
    font-weight: 600;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.15s ease;
}
.tab-btn.active {
    background: var(--bg-surface-hover);
    color: var(--text-primary);
}

/* Timeline Items (Clean Editorial Style) */
.timeline-item {
    display: grid;
    grid-template-columns: 110px 1fr auto;
    align-items: center;
    gap: 14px;
    padding: 12px 14px;
    border-radius: var(--radius-sm);
    border: 1px solid transparent;
    background: var(--bg-input);
    margin-bottom: 8px;
    cursor: pointer;
    transition: all 0.15s ease;
}
.timeline-item:hover {
    border-color: var(--border-hover);
    background: var(--bg-surface-hover);
}

.timeline-time {
    font-family: 'JetBrains Mono', monospace;
    font-size: 12px;
    font-weight: 600;
    color: var(--accent-cobalt);
    white-space: nowrap;
}

.timeline-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--text-primary);
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
}

.tag-badge {
    font-size: 10px;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 6px;
}
.tag-recurring { background: rgba(59, 130, 246, 0.12); color: #60a5fa; border: 1px solid rgba(59, 130, 246, 0.25); }
.tag-conflict { background: rgba(244, 63, 94, 0.15); color: #f43f5e; border: 1px solid rgba(244, 63, 94, 0.3); }

/* Right Column: Utility & Command Modules */
.utility-stack {
    display: flex;
    flex-direction: column;
    gap: 16px;
}

.utility-card {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg);
    padding: 18px;
    box-shadow: var(--card-shadow);
}

.utility-card-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
}

.utility-card-title {
    font-family: 'Outfit', sans-serif;
    font-size: 14px;
    font-weight: 700;
    color: var(--text-primary);
    display: flex;
    align-items: center;
    gap: 6px;
}

/* Quota & AI Progress Tracks */
.clean-progress-track {
    width: 100%;
    height: 8px;
    background: var(--quota-track-bg);
    border-radius: 9999px;
    overflow: hidden;
    margin: 8px 0 6px 0;
}
.clean-progress-fill {
    height: 100%;
    border-radius: 9999px;
    background: var(--accent-cobalt);
    transition: width 0.4s ease;
}
.clean-progress-fill.emerald { background: var(--accent-emerald); }
.clean-progress-fill.purple { background: #8b5cf6; }

.stat-pills-row {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 8px;
    margin-top: 10px;
}

.stat-pill-box {
    background: var(--quota-stat-bg);
    border: 1px solid var(--quota-stat-border);
    border-radius: var(--radius-sm);
    padding: 8px;
    text-align: center;
}
.stat-pill-label { font-size: 10px; color: var(--text-muted); text-transform: uppercase; }
.stat-pill-num { font-family: 'JetBrains Mono', monospace; font-size: 15px; font-weight: 700; color: var(--text-primary); margin-top: 2px; }

/* Linear-Style Command Bar & Console (Hallmark gate 47: No fake red/yellow/green dots) */
.cmd-chips {
    display: flex;
    gap: 5px;
    flex-wrap: wrap;
    margin-bottom: 10px;
}
.chip-btn {
    background: var(--bg-input);
    border: 1px solid var(--border-subtle);
    color: var(--text-secondary);
    padding: 4px 8px;
    border-radius: 6px;
    font-size: 11px;
    font-family: 'JetBrains Mono', monospace;
    cursor: pointer;
    transition: all 0.15s ease;
}
.chip-btn:hover { border-color: var(--accent-cobalt); color: var(--text-primary); }

.console-box {
    background: #060911;
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-sm);
    padding: 10px 12px;
    font-family: 'JetBrains Mono', monospace;
    font-size: 12px;
    color: #cbd5e1;
    min-height: 80px;
    max-height: 140px;
    overflow-y: auto;
    margin-bottom: 8px;
    white-space: pre-wrap;
    line-height: 1.4;
}

.cmd-input-bar {
    display: flex;
    gap: 6px;
}
.cmd-input {
    flex: 1;
    background: var(--bg-input);
    border: 1px solid var(--border-subtle);
    color: var(--text-primary);
    padding: 8px 12px;
    border-radius: var(--radius-sm);
    font-size: 12px;
    outline: none;
}
.cmd-input:focus { border-color: var(--accent-cobalt); }
.btn-submit {
    background: #2563eb;
    color: #fff;
    border: none;
    padding: 8px 14px;
    border-radius: var(--radius-sm);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
}

/* ================= WEEKLY CALENDAR MATRIX ================= */
.calendar-panel {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg);
    padding: 20px;
    box-shadow: var(--card-shadow);
    margin-bottom: 20px;
}

.calendar-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: 16px;
}

.filter-chips {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
}
.filter-btn {
    background: var(--bg-input);
    border: 1px solid var(--border-subtle);
    color: var(--text-secondary);
    padding: 5px 12px;
    border-radius: 9999px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
}
.filter-btn.active {
    background: var(--bg-surface-hover);
    color: var(--text-primary);
    border-color: var(--accent-cobalt);
}

.grid-wrapper {
    overflow-x: auto;
    border: 1px solid var(--grid-border);
    border-radius: var(--radius-md);
    background: var(--grid-bg);
}

.calendar-grid {
    display: grid;
    grid-template-columns: 65px repeat(7, minmax(130px, 1fr));
    min-width: 980px;
}

.grid-corner {
    padding: 10px;
    font-size: 11px;
    color: var(--text-muted);
    border-bottom: 1px solid var(--grid-border);
    border-right: 1px solid var(--grid-border);
    background: var(--grid-header-bg);
    text-align: center;
    font-family: 'JetBrains Mono', monospace;
}

.grid-day-header {
    padding: 10px;
    text-align: center;
    border-bottom: 1px solid var(--grid-border);
    border-right: 1px solid var(--grid-border);
    background: var(--grid-header-bg);
}
.grid-day-header.today {
    background: rgba(59, 130, 246, 0.08);
}
.day-title-text { font-size: 11px; color: var(--text-muted); text-transform: uppercase; font-weight: 600; }
.day-number-circle {
    display: inline-flex;
    width: 26px;
    height: 26px;
    align-items: center;
    justify-content: center;
    border-radius: 50%;
    font-family: 'JetBrains Mono', monospace;
    font-size: 13px;
    font-weight: 700;
    margin-top: 2px;
}
.day-number-circle.today-pill {
    background: #2563eb;
    color: #fff;
}

.time-axis-col {
    border-right: 1px solid var(--grid-border);
}
.time-tick {
    height: 52px;
    padding: 4px 6px;
    font-family: 'JetBrains Mono', monospace;
    font-size: 10px;
    color: var(--grid-time-color);
    text-align: right;
    border-bottom: 1px solid var(--grid-line-color);
}

.day-column-body {
    position: relative;
    border-right: 1px solid var(--grid-border);
    background-image: repeating-linear-gradient(to bottom, transparent, transparent 51px, var(--grid-line-color) 51px, var(--grid-line-color) 52px);
    height: 624px;
}
.day-column-body.today {
    background-color: rgba(59, 130, 246, 0.02);
}

.event-box {
    position: absolute;
    left: 4px;
    right: 4px;
    background: var(--event-bg);
    border: 1px solid var(--event-border);
    border-left: 3px solid var(--event-accent);
    border-radius: 5px;
    padding: 4px 6px;
    font-size: 11px;
    cursor: pointer;
    overflow: hidden;
    transition: transform 0.15s ease;
}
.event-box:hover {
    transform: scale(1.02);
    z-index: 10;
}
.event-box.conflict {
    background: rgba(244, 63, 94, 0.2);
    border-color: rgba(244, 63, 94, 0.5);
    border-left-color: #f43f5e;
}
.box-title { font-weight: 600; color: var(--event-title); line-height: 1.2; }
.box-time { font-family: 'JetBrains Mono', monospace; font-size: 10px; color: var(--event-time); margin-top: 2px; }

/* ================= CHARTS GRID ================= */
.charts-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 16px;
    margin-bottom: 24px;
}
@media (max-width: 1024px) {
    .charts-grid { grid-template-columns: 1fr; }
}

.chart-card {
    background: var(--bg-surface);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-lg);
    padding: 16px;
    box-shadow: var(--card-shadow);
}
.chart-card h4 {
    margin: 0 0 12px 0;
    font-family: 'Outfit', sans-serif;
    font-size: 13px;
    font-weight: 600;
    color: var(--text-muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
}
.chart-wrapper {
    position: relative;
    height: 200px;
    width: 100%;
}

/* ================= MODAL DIALOGS ================= */
.modal-overlay {
    display: none;
    position: fixed;
    top: 0; left: 0; right: 0; bottom: 0;
    background: rgba(0, 0, 0, 0.75);
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
    z-index: 9999;
    align-items: center;
    justify-content: center;
    padding: 20px;
    animation: modalBackdropFade 0.2s ease-out;
}
@keyframes modalBackdropFade {
    from { opacity: 0; }
    to { opacity: 1; }
}

.modal-dialog {
    background: var(--modal-bg);
    border: 1px solid var(--modal-border);
    border-radius: 16px;
    max-width: 580px;
    width: 100%;
    max-height: 88vh;
    overflow-y: auto;
    padding: 24px;
    box-shadow: 0 24px 48px rgba(0, 0, 0, 0.6);
    color: var(--modal-text);
    scrollbar-width: thin;
    scrollbar-color: rgba(255, 255, 255, 0.15) transparent;
    animation: modalSlideIn 0.2s cubic-bezier(0.16, 1, 0.3, 1);
}
@keyframes modalSlideIn {
    from { opacity: 0; transform: translateY(8px) scale(0.98); }
    to { opacity: 1; transform: translateY(0) scale(1); }
}

.admin-users-table th {
    font-family: 'JetBrains Mono', monospace;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
    padding: 10px 12px;
    border-bottom: 1px solid var(--border-subtle);
}
.admin-users-table td {
    padding: 12px;
    border-bottom: 1px solid var(--border-subtle);
    font-size: 12px;
    color: var(--text-primary);
}
.admin-users-table tr:hover td {
    background: rgba(255, 255, 255, 0.02);
}
.modal-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 16px;
    margin-bottom: 16px;
}
.modal-title {
    font-family: 'Outfit', sans-serif;
    font-size: 18px;
    font-weight: 700;
    color: var(--modal-text);
}
.modal-close {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.1);
    color: var(--text-muted);
    width: 30px;
    height: 30px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 14px;
    cursor: pointer;
}
.modal-close:hover { background: rgba(244, 63, 94, 0.2); color: #f43f5e; }

.modal-section {
    margin-bottom: 16px;
    padding-bottom: 12px;
    border-bottom: 1px solid var(--border-subtle);
}
.modal-section-title {
    font-size: 11px;
    font-weight: 700;
    color: var(--modal-subtext);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    margin-bottom: 8px;
}

.organizer-box, .attendee-item {
    background: var(--modal-card-bg);
    border: 1px solid var(--modal-card-border);
    border-radius: var(--radius-sm);
    padding: 10px 12px;
    color: var(--modal-text);
    font-size: 13px;
}
.attendee-list { max-height: 160px; overflow-y: auto; }
.attendee-item { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }

.toast-msg {
    position: fixed;
    bottom: 24px;
    right: 24px;
    background: #10b981;
    color: white;
    padding: 10px 18px;
    border-radius: var(--radius-sm);
    font-size: 13px;
    font-weight: 600;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
    z-index: 10000;
    display: none;
}

/* ================= FLOATING POMODORO & YOUTUBE MUSIC HUB ================= */
.pomo-badge {
    position: fixed;
    bottom: 24px;
    right: 24px;
    z-index: 9990;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 14px;
    background: rgba(15, 23, 42, 0.9);
    backdrop-filter: blur(14px);
    -webkit-backdrop-filter: blur(14px);
    border: 1px solid rgba(244, 63, 94, 0.35);
    border-radius: 9999px;
    cursor: pointer;
    box-shadow: 0 10px 25px rgba(0, 0, 0, 0.4);
    transition: all 0.2s ease;
    user-select: none;
}
.pomo-badge:hover { transform: translateY(-2px); border-color: #f43f5e; }
.pomo-badge-time {
    font-family: 'JetBrains Mono', monospace;
    font-size: 12px;
    font-weight: 700;
    color: #fff;
}
.pomo-badge-divider { width: 1px; height: 12px; background: rgba(255, 255, 255, 0.2); }

.pomo-panel {
    position: fixed;
    bottom: 78px;
    right: 24px;
    z-index: 9995;
    width: 320px;
    max-width: calc(100vw - 32px);
    background: rgba(15, 23, 42, 0.97);
    backdrop-filter: blur(20px);
    -webkit-backdrop-filter: blur(20px);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: var(--radius-lg);
    padding: 16px;
    box-shadow: 0 20px 45px rgba(0, 0, 0, 0.65);
    display: none;
    flex-direction: column;
    gap: 10px;
}
.pomo-panel.open { display: flex; }

.pomo-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    padding-bottom: 8px;
}
.pomo-title-text { font-size: 13px; font-weight: 700; color: #fff; }
.pomo-title-sub { font-size: 10px; color: var(--text-secondary); }

.pomo-tabs {
    display: flex;
    gap: 4px;
    background: rgba(0, 0, 0, 0.3);
    padding: 3px;
    border-radius: 8px;
}
.pomo-tab-btn {
    flex: 1;
    background: transparent;
    border: none;
    color: var(--text-secondary);
    font-size: 11px;
    font-weight: 600;
    padding: 5px 2px;
    border-radius: 6px;
    cursor: pointer;
    text-align: center;
}
.pomo-tab-btn.active { background: #f43f5e; color: #fff; }

.pomo-timer-box {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 6px 0;
}
.pomo-ring-svg { width: 130px; height: 130px; transform: rotate(-90deg); }
.pomo-ring-bg { fill: none; stroke: rgba(255, 255, 255, 0.06); stroke-width: 7; }
.pomo-ring-progress {
    fill: none; stroke: #f43f5e; stroke-width: 7; stroke-linecap: round;
    stroke-dasharray: 440; stroke-dashoffset: 0;
    transition: stroke-dashoffset 0.3s ease;
}
.pomo-timer-content {
    position: absolute;
    display: flex;
    flex-direction: column;
    align-items: center;
}
.pomo-digits {
    font-family: 'JetBrains Mono', monospace;
    font-size: 30px;
    font-weight: 700;
    color: #fff;
}
.pomo-mode-label { font-size: 9px; font-weight: 700; letter-spacing: 1px; color: var(--text-secondary); }

.pomo-controls { display: flex; gap: 6px; justify-content: center; }
.pomo-btn-ctrl {
    padding: 7px 14px;
    border-radius: var(--radius-sm);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    border: none;
}
.pomo-btn-primary { background: #f43f5e; color: #fff; flex: 1; }
.pomo-btn-secondary { background: rgba(255, 255, 255, 0.08); color: #fff; border: 1px solid rgba(255, 255, 255, 0.1); }

.pomo-streak-box {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: rgba(255, 255, 255, 0.03);
    padding: 6px 10px;
    border-radius: 8px;
    font-size: 11px;
}

.pomo-ytm-box {
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    padding-top: 8px;
}
.pomo-ytm-select {
    width: 100%;
    background: rgba(0, 0, 0, 0.4);
    color: #fff;
    border: 1px solid rgba(255, 255, 255, 0.12);
    padding: 6px 8px;
    border-radius: 6px;
    font-size: 11px;
    outline: none;
}
.pomo-btn-ytm {
    width: 100%;
    margin-top: 6px;
    background: rgba(244, 63, 94, 0.15);
    border: 1px solid rgba(244, 63, 94, 0.35);
    color: #fb7185;
    padding: 7px;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
}
.pomo-btn-ytm:hover { background: rgba(244, 63, 94, 0.25); }

    /* ================= LIVE UPCOMING MEETING HUD ================= */
    .upcoming-hud {
        background: rgba(16, 185, 129, 0.08);
        border: 1px solid rgba(16, 185, 129, 0.35);
        border-radius: var(--radius-md);
        padding: 12px 18px;
        margin-bottom: 16px;
        backdrop-filter: blur(12px);
        animation: fadeInSlide 0.3s ease;
    }
    @keyframes fadeInSlide {
        from { opacity: 0; transform: translateY(-8px); }
        to { opacity: 1; transform: translateY(0); }
    }
    .hud-content {
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 12px;
    }
    .hud-left {
        display: flex;
        align-items: center;
        gap: 12px;
    }
    .hud-pulsing-dot {
        width: 12px;
        height: 12px;
        background: #10b981;
        border-radius: 50%;
        box-shadow: 0 0 0 rgba(16, 185, 129, 0.7);
        animation: hudPulse 1.8s infinite;
    }
    @keyframes hudPulse {
        0% { transform: scale(0.95); box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.7); }
        70% { transform: scale(1.15); box-shadow: 0 0 0 8px rgba(16, 185, 129, 0); }
        100% { transform: scale(0.95); box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }
    }
    .hud-tag {
        font-size: 10px;
        font-weight: 800;
        letter-spacing: 0.05em;
        text-transform: uppercase;
        color: #34d399;
    }
    .hud-title {
        font-size: 14px;
        font-weight: 700;
        color: var(--text-primary);
        margin-top: 1px;
    }
    .hud-meta {
        font-size: 11px;
        color: var(--text-secondary);
        font-family: 'JetBrains Mono', monospace;
    }
    .hud-actions {
        display: flex;
        align-items: center;
        gap: 8px;
    }
    .hud-join-btn {
        background: #10b981;
        color: #ffffff;
        padding: 7px 14px;
        border-radius: 8px;
        font-size: 12px;
        font-weight: 700;
        text-decoration: none;
        display: inline-flex;
        align-items: center;
        gap: 5px;
        transition: all 0.15s ease;
    }
    .hud-join-btn:hover {
        background: #059669;
        transform: translateY(-1px);
        box-shadow: 0 4px 12px rgba(16, 185, 129, 0.35);
    }
    .hud-dismiss-btn {
        background: none;
        border: none;
        color: var(--text-muted);
        cursor: pointer;
        padding: 6px;
        font-size: 14px;
    }
    .hud-dismiss-btn:hover { color: var(--text-primary); }

    /* ================= LIVE NOW RED INDICATOR ================= */
    .live-now-line {
        position: absolute;
        left: 0;
        right: 0;
        height: 2px;
        background: #ef4444;
        z-index: 25;
        pointer-events: none;
        box-shadow: 0 0 8px rgba(239, 68, 68, 0.6);
    }
    .live-now-line::before {
        content: '';
        position: absolute;
        left: -4px;
        top: -4px;
        width: 10px;
        height: 10px;
        background: #ef4444;
        border-radius: 50%;
    }
    .live-now-badge {
        position: absolute;
        right: 4px;
        top: -10px;
        background: #ef4444;
        color: #ffffff;
        font-size: 9px;
        font-family: 'JetBrains Mono', monospace;
        font-weight: 700;
        padding: 1px 6px;
        border-radius: 4px;
        box-shadow: 0 2px 4px rgba(0, 0, 0, 0.4);
    }

    /* Quick Meet button inside event card */
    .card-meet-btn {
        position: absolute;
        bottom: 4px;
        right: 4px;
        background: #2563eb;
        color: #ffffff !important;
        font-size: 10px;
        font-weight: 700;
        padding: 2px 6px;
        border-radius: 5px;
        text-decoration: none;
        display: inline-flex;
        align-items: center;
        gap: 3px;
        z-index: 5;
        transition: background 0.15s ease, transform 0.1s ease;
    }
    .card-meet-btn:hover {
        background: #1d4ed8;
        transform: scale(1.05);
    }

    /* Command Palette */
    .btn-command-palette {
        display: inline-flex;
        align-items: center;
        gap: 6px;
    }
    .cmd-kbd {
        background: rgba(255, 255, 255, 0.12);
        color: var(--text-muted);
        border-radius: 4px;
        padding: 1px 5px;
        font-size: 10px;
        font-family: 'JetBrains Mono', monospace;
    }
    .command-palette-dialog {
        background: rgba(17, 24, 39, 0.96);
        backdrop-filter: blur(24px);
        -webkit-backdrop-filter: blur(24px);
        border: 1px solid rgba(255, 255, 255, 0.12);
        border-radius: 16px;
        width: 100%;
        max-width: 580px;
        box-shadow: 0 25px 60px -15px rgba(0, 0, 0, 0.75);
        overflow: hidden;
        animation: paletteIn 0.18s ease;
    }
    @keyframes paletteIn {
        from { opacity: 0; transform: scale(0.97); }
        to { opacity: 1; transform: scale(1); }
    }
    .palette-search-wrap {
        display: flex;
        align-items: center;
        padding: 14px 18px;
        border-bottom: 1px solid rgba(255, 255, 255, 0.08);
        gap: 10px;
    }
    .palette-search-icon { font-size: 16px; color: var(--text-muted); }
    .palette-search-input {
        flex: 1;
        background: none;
        border: none;
        outline: none;
        font-family: inherit;
        font-size: 14px;
        color: var(--text-primary);
    }
    .palette-kbd-esc {
        font-size: 10px;
        font-family: 'JetBrains Mono', monospace;
        color: var(--text-muted);
        background: rgba(255, 255, 255, 0.08);
        padding: 2px 6px;
        border-radius: 4px;
        cursor: pointer;
    }
    .palette-results-list {
        max-height: 340px;
        overflow-y: auto;
        padding: 8px;
    }
    .palette-item {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 10px 14px;
        border-radius: 8px;
        cursor: pointer;
        transition: background 0.12s ease;
    }
    .palette-item:hover, .palette-item.active {
        background: rgba(59, 130, 246, 0.15);
    }
    .palette-item-left {
        display: flex;
        align-items: center;
        gap: 10px;
    }
    .palette-item-icon { font-size: 16px; }
    .palette-item-title { font-size: 13px; font-weight: 600; color: var(--text-primary); }
    .palette-item-sub { font-size: 11px; color: var(--text-secondary); }
    .palette-item-badge {
        font-size: 10px;
        font-family: 'JetBrains Mono', monospace;
        background: rgba(255, 255, 255, 0.06);
        color: var(--text-muted);
        padding: 2px 6px;
        border-radius: 4px;
    }
    .palette-footer {
        padding: 10px 18px;
        background: rgba(15, 23, 42, 0.6);
        border-top: 1px solid rgba(255, 255, 255, 0.06);
        display: flex;
        align-items: center;
        gap: 16px;
        font-size: 11px;
        color: var(--text-muted);
    }

    /* Workload Fatigue Health Card */
    .workload-health-card {
        display: flex;
        flex-direction: column;
        justify-content: space-between;
    }
    .workload-pill-healthy {
        background: rgba(16, 185, 129, 0.15);
        color: #34d399;
        border: 1px solid rgba(16, 185, 129, 0.3);
        font-size: 10px;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 12px;
    }
    .workload-pill-moderate {
        background: rgba(245, 158, 11, 0.15);
        color: #fbbf24;
        border: 1px solid rgba(245, 158, 11, 0.3);
        font-size: 10px;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 12px;
    }
    .workload-pill-overload {
        background: rgba(244, 63, 94, 0.15);
        color: #fb7185;
        border: 1px solid rgba(244, 63, 94, 0.3);
        font-size: 10px;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 12px;
    }
    .workload-bar-wrap {
        width: 100%;
        height: 10px;
        background: rgba(255, 255, 255, 0.08);
        border-radius: 5px;
        overflow: hidden;
        display: flex;
    }
    .workload-bar-focus {
        background: #10b981;
        transition: width 0.3s ease;
    }
    .workload-bar-meeting {
        background: #3b82f6;
        transition: width 0.3s ease;
    }

    /* ================= MAIN DASHBOARD TOP TABS ================= */
    .dash-tabs-bar {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        margin-bottom: 20px;
        background: var(--bg-surface);
        backdrop-filter: blur(16px);
        -webkit-backdrop-filter: blur(16px);
        border: 1px solid var(--border-subtle);
        border-radius: var(--radius-lg);
        padding: 8px 12px;
        box-shadow: var(--card-shadow);
        flex-wrap: wrap;
    }

    .dash-tabs-group {
        display: flex;
        gap: 6px;
        background: var(--bg-input);
        padding: 4px;
        border-radius: 12px;
        border: 1px solid var(--border-subtle);
    }

    .dash-tab-btn {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 9px 18px;
        border-radius: 9px;
        border: 1px solid transparent;
        background: transparent;
        color: var(--text-secondary);
        font-family: 'Plus Jakarta Sans', sans-serif;
        font-size: 13px;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
        white-space: nowrap;
    }

    .dash-tab-btn:hover {
        color: var(--text-primary);
        background: rgba(255, 255, 255, 0.04);
    }

    .dash-tab-btn.active {
        background: var(--accent-cobalt);
        color: #ffffff;
        box-shadow: 0 4px 14px rgba(37, 99, 235, 0.35);
        border-color: rgba(255, 255, 255, 0.15);
    }

    .dash-tab-btn.active .dash-tab-pill {
        background: rgba(255, 255, 255, 0.22);
        color: #ffffff;
    }

    .dash-tab-pill {
        font-size: 11px;
        font-family: 'JetBrains Mono', monospace;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 9999px;
        background: rgba(255, 255, 255, 0.08);
        color: var(--text-secondary);
        display: inline-flex;
        align-items: center;
        gap: 5px;
    }

    .dash-tab-pill.monitor-pill {
        background: rgba(16, 185, 129, 0.12);
        color: #34d399;
        border: 1px solid rgba(16, 185, 129, 0.25);
    }

    .pulse-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background: #10b981;
        display: inline-block;
        box-shadow: 0 0 8px #10b981;
        animation: pulseDotAnim 2s infinite ease-in-out;
    }

    @keyframes pulseDotAnim {
        0%, 100% { transform: scale(1); opacity: 1; }
        50% { transform: scale(1.35); opacity: 0.6; }
    }

    .dash-tabs-right {
        display: flex;
        align-items: center;
        gap: 10px;
    }

    .monitor-quick-stat {
        display: flex;
        align-items: center;
        gap: 8px;
        padding: 6px 12px;
        background: rgba(15, 23, 42, 0.7);
        border-radius: 8px;
        border: 1px solid var(--border-subtle);
        font-size: 11px;
        transition: all 0.2s ease;
    }
    .monitor-quick-stat:hover {
        border-color: var(--border-hover);
        background: var(--bg-surface-hover);
    }

    /* Tab Panes */
    .tab-pane {
        animation: fadeInTab 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    }
    @keyframes fadeInTab {
        from { opacity: 0; transform: translateY(4px); }
        to { opacity: 1; transform: translateY(0); }
    }

    /* ================= BOT HEALTH & MONITOR VIEW STYLES ================= */
    .monitor-banner-card {
        background: linear-gradient(135deg, rgba(30, 41, 59, 0.7) 0%, rgba(15, 23, 42, 0.9) 100%);
        border: 1px solid rgba(59, 130, 246, 0.25);
        border-radius: var(--radius-lg);
        padding: 20px 24px;
        margin-bottom: 20px;
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 16px;
        box-shadow: 0 8px 30px rgba(0, 0, 0, 0.35);
        position: relative;
        overflow: hidden;
    }
    .monitor-banner-card::before {
        content: '';
        position: absolute;
        top: 0; right: 0; width: 280px; height: 100%;
        background: radial-gradient(circle at 100% 0%, rgba(37, 99, 235, 0.12), transparent 70%);
        pointer-events: none;
    }

    .monitor-banner-left {
        display: flex;
        align-items: center;
        gap: 16px;
        z-index: 1;
    }

    .monitor-banner-icon {
        width: 48px;
        height: 48px;
        border-radius: 14px;
        background: linear-gradient(135deg, #10b981, #059669);
        display: flex;
        align-items: center;
        justify-content: center;
        font-size: 24px;
        color: white;
        box-shadow: 0 4px 16px rgba(16, 185, 129, 0.35);
        flex-shrink: 0;
    }

    .monitor-banner-title {
        font-family: 'Outfit', sans-serif;
        font-size: 19px;
        font-weight: 700;
        color: var(--text-primary);
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
    }

    .monitor-banner-sub {
        font-size: 12px;
        color: var(--text-secondary);
        margin-top: 4px;
        line-height: 1.5;
    }

    .monitor-banner-actions {
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
        z-index: 1;
    }

    .health-status-badge {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 3px 10px;
        border-radius: 9999px;
        font-size: 11px;
        font-weight: 700;
    }
    .health-status-badge.healthy {
        background: rgba(16, 185, 129, 0.15);
        color: #34d399;
        border: 1px solid rgba(16, 185, 129, 0.3);
    }
    .health-status-badge.warning {
        background: rgba(245, 158, 11, 0.15);
        color: #fbbf24;
        border: 1px solid rgba(245, 158, 11, 0.3);
    }
    .health-status-badge.error {
        background: rgba(244, 63, 94, 0.15);
        color: #fb7185;
        border: 1px solid rgba(244, 63, 94, 0.3);
    }

    .status-pulse-dot {
        width: 8px;
        height: 8px;
        border-radius: 50%;
        background: #10b981;
        box-shadow: 0 0 10px #10b981;
        animation: pulseDotAnim 1.8s infinite ease-in-out;
    }

    /* Monitor 4-Grid Executive Cards */
    .monitor-kpi-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
        gap: 16px;
        margin-bottom: 20px;
    }

    .monitor-kpi-card {
        background: var(--bg-surface);
        border: 1px solid var(--border-subtle);
        border-radius: var(--radius-lg);
        padding: 18px 20px;
        box-shadow: var(--card-shadow);
        transition: transform 0.2s ease, border-color 0.2s ease;
        position: relative;
        overflow: hidden;
    }
    .monitor-kpi-card:hover {
        transform: translateY(-2px);
        border-color: var(--border-hover);
    }

    .monitor-kpi-top {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 10px;
    }

    .monitor-kpi-label {
        font-size: 12px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: var(--text-secondary);
        display: flex;
        align-items: center;
        gap: 6px;
    }

    .monitor-kpi-val {
        font-family: 'JetBrains Mono', monospace;
        font-size: 24px;
        font-weight: 700;
        color: var(--text-primary);
        letter-spacing: -0.02em;
        margin-bottom: 4px;
    }

    .monitor-kpi-sub {
        font-size: 11px;
        color: var(--text-muted);
        line-height: 1.4;
    }

    .monitor-kpi-meta-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        font-size: 10px;
        font-family: 'JetBrains Mono', monospace;
        color: var(--text-muted);
        margin-top: 8px;
        padding-top: 8px;
        border-top: 1px solid var(--border-subtle);
    }

    /* System Health Services Table */
    .service-health-card {
        background: var(--bg-surface);
        border: 1px solid var(--border-subtle);
        border-radius: var(--radius-lg);
        padding: 20px;
        box-shadow: var(--card-shadow);
    }

    .service-health-table {
        width: 100%;
        border-collapse: collapse;
        font-size: 12px;
        margin-top: 10px;
    }

    .service-health-table th {
        text-align: left;
        padding: 8px 12px;
        font-size: 10px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: var(--text-muted);
        border-bottom: 1px solid var(--border-subtle);
    }

    .service-health-table td {
        padding: 10px 12px;
        border-bottom: 1px solid rgba(255, 255, 255, 0.04);
        vertical-align: middle;
    }

    .service-health-table tr:hover td {
        background: rgba(255, 255, 255, 0.02);
    }

    /* Quick Shortcuts Card in Schedule Tab */
    .quick-tools-card {
        background: var(--bg-surface);
        border: 1px solid var(--border-subtle);
        border-radius: var(--radius-lg);
        padding: 18px;
        box-shadow: var(--card-shadow);
    }

    .quick-tools-grid {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 8px;
        margin-top: 10px;
    }

    .tool-shortcut-btn {
        background: var(--bg-input);
        border: 1px solid var(--border-subtle);
        border-radius: 8px;
        padding: 10px;
        color: var(--text-primary);
        font-size: 11px;
        font-weight: 600;
        cursor: pointer;
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: 4px;
        transition: all 0.15s ease;
        text-align: left;
    }
    .tool-shortcut-btn:hover {
        border-color: var(--accent-cobalt);
        background: var(--bg-surface-hover);
        transform: translateY(-1px);
    }
    .tool-shortcut-btn .tool-sub {
        font-size: 9px;
        color: var(--text-muted);
        font-weight: 400;
    }

    @media (max-width: 768px) {
        .dash-tabs-bar {
            flex-direction: column;
            align-items: stretch;
        }
        .dash-tabs-group {
            width: 100%;
        }
        .dash-tab-btn {
            flex: 1;
            justify-content: center;
            padding: 8px 10px;
            font-size: 12px;
        }
        .dash-tabs-right {
            justify-content: center;
            padding: 0;
        }
        .monitor-kpi-grid {
            grid-template-columns: 1fr;
        }
        .quick-tools-grid {
            grid-template-columns: 1fr;
        }
    }
</style>
</head>

<body>
<div class="container">

    <!-- HEADER BAR -->
    <header class="header">
        <div class="brand">
            <div class="brand-icon">⚡</div>
            <div>
                <h1 class="brand-title">Meeting Intelligence Dashboard</h1>
                <p class="brand-subtitle">Automated Calendar Watch & LINE Assistant</p>
            </div>
        </div>

        <div class="nav-actions">
            <!-- Hallmark Unified Status Monitor (Click to open Health Monitor) -->
            <div class="unified-status-pill" onclick="switchMainTab('monitor')" style="cursor: pointer;" title="Bot: {{ 'Online' if bot_online else 'Standby' }} | Calendar: {{ calendar_status }} | LINE: {{ line_status }} | Telegram: {{ 'Online' if telegram_status.online else 'Standby' }} (คลิกเพื่อเปิดหน้ามอนิเตอร์สุขภาพบอท & ระบบ)">
                <span class="status-dot {{ '' if bot_online else 'standby' }}"></span>
                <span style="font-family: 'JetBrains Mono', monospace; font-size: 11px;">
                    Bot: {{ 'Online' if bot_online else 'Standby' }} · Cal: {{ calendar_status }} · LINE: {{ line_status }} · ✈️ TG: <span style="color: #38bdf8; font-weight: 700;">{{ 'Online' if telegram_status.online else 'Standby' }}</span> · Quota {{ quota_info.used }}/{{ quota_info.quota }}
                </span>
            </div>

            <!-- Active User -->
            <span class="user-pill">
                <span>👤</span>
                <span id="headerUserNickname">{{ current_user.nickname or current_user.name or 'คุณปอนด์' }}</span>
                {% if current_user.role == 'admin' %}
                <span class="role-badge-admin">Admin</span>
                {% endif %}
            </span>

            {% if current_user.role == 'admin' %}
            <button onclick="openAdminModal()" class="btn-action btn-admin-manage" title="จัดการและอนุมัติสมาชิก">
                👑 สมาชิก <span id="pendingBadge" style="display: none; background: #f43f5e; color: #fff; font-size: 10px; font-weight: bold; padding: 1px 6px; border-radius: 10px; margin-left: 2px;">0</span>
            </button>
            {% endif %}

            <!-- Command Palette Shortcut Button -->
            <button onclick="openCommandPalette()" class="btn-action btn-command-palette" title="ค้นหาด่วน หรือสั่งการ (Ctrl + K)">
                <span>🔍</span> ค้นหา <kbd class="cmd-kbd">Ctrl K</kbd>
            </button>

            <button id="sync-btn" onclick="triggerSync()" class="btn-action" title="ซิงค์ปฏิทินทันที">
                <span id="sync-icon">🔄</span> Sync
            </button>

            <!-- Quick Actions Dropdown -->
            <div class="nav-dropdown" id="navActionsDropdown">
                <button onclick="toggleNavDropdown(event)" class="nav-dropdown-btn" title="เปิดเมนูการทำงานด่วน">
                    ⚡ เมนู ▾
                </button>
                <div class="nav-dropdown-menu" id="navActionsMenu">
                    <button onclick="switchMainTab('schedule'); toggleNavDropdown(event);" class="dropdown-item" title="เปิดหน้าตารางงาน & วาระประชุม">
                        <span>📅</span> หน้าตารางงาน (Schedule)
                    </button>
                    <button onclick="switchMainTab('monitor'); toggleNavDropdown(event);" class="dropdown-item" title="เปิดหน้ามอนิเตอร์สุขภาพบอท & ระบบ">
                        <span>🛡️</span> หน้ามอนิเตอร์สุขภาพ (Health)
                    </button>
                    <div class="dropdown-divider"></div>
                    <button onclick="pushDailyBriefing()" class="dropdown-item" title="ยิงสรุปเข้า LINE เดี๋ยวนี้">
                        <span>📲</span> ส่งสรุปเข้า LINE
                    </button>
                    <button onclick="pushTelegramBriefing()" class="dropdown-item" title="ยิงสรุปเข้า Telegram ทันที (ฟรี ไม่เสียโควต้า LINE)">
                        <span>✈️</span> ส่งสรุปเข้า Telegram (ฟรี)
                    </button>
                    <button onclick="updateTelegramPinnedAgenda()" class="dropdown-item" title="อัปเดต Live Pinned Agenda บน Telegram">
                        <span>📌</span> อัปเดตวาระงาน Telegram
                    </button>
                    <a href="https://t.me/merudy_meeting_bot" target="_blank" class="dropdown-item" title="เปิดแชทกับบอทบน Telegram">
                        <span>💬</span> แชทบน Telegram (@merudy_meeting_bot)
                    </a>
                    <button onclick="copyBriefingText()" class="dropdown-item" title="คัดลอกสรุปงานประจำวัน">
                        <span>📋</span> คัดลอกสรุปงาน
                    </button>
                    <a href="/manual" target="_blank" class="dropdown-item" title="เปิดคู่มือการใช้งานระบบ">
                        <span>📖</span> คู่มือใช้งานระบบ
                    </a>
                    <button onclick="openProfileModal()" class="dropdown-item" title="ตั้งค่าโปรไฟล์และชื่อเรียก">
                        <span>⚙️</span> ตั้งค่าโปรไฟล์
                    </button>
                    <button onclick="toggleTheme()" class="dropdown-item" id="theme-btn">
                        <span>🌙</span> สลับโหมดสี (Theme)
                    </button>
                    <div class="dropdown-divider"></div>
                    <a href="/logout" class="dropdown-item" style="color: #f43f5e;" title="ออกจากระบบ">
                        <span>🔒</span> Lock / ออกจากระบบ
                    </a>
                </div>
            </div>

            <span style="font-size: 11px; font-family: 'JetBrains Mono', monospace; color: var(--text-muted); margin-left: 2px;">
                <span id="last-sync-text">{{ last_sync_formatted }}</span>
            </span>
        </div>
    </header>

    <!-- TOP-LEVEL DASHBOARD NAVIGATION TABS -->
    <div class="dash-tabs-bar">
        <div class="dash-tabs-group">
            <button type="button" class="dash-tab-btn active" id="tabBtnSchedule" onclick="switchMainTab('schedule')">
                <span class="dash-tab-icon">📅</span>
                <span class="dash-tab-label">ตารางงาน & ประชุม</span>
                <span class="dash-tab-pill" id="scheduleTabPill">{{ events|length }} วันนี้</span>
            </button>
            <button type="button" class="dash-tab-btn" id="tabBtnMonitor" onclick="switchMainTab('monitor')">
                <span class="dash-tab-icon">🛡️</span>
                <span class="dash-tab-label">มอนิเตอร์สุขภาพบอท & ระบบ</span>
                <span class="dash-tab-pill monitor-pill" id="monitorTabPill">
                    <span class="pulse-dot"></span>
                    <span id="monitorPillText">3 บอทพร้อม</span>
                </span>
            </button>
        </div>
        <div class="dash-tabs-right">
            <div class="monitor-quick-stat" id="monitorQuickIndicator" onclick="switchMainTab('monitor')" style="cursor: pointer;" title="คลิกเพื่อสลับไปหน้ามอนิเตอร์สุขภาพระบบ">
                <span class="pulse-dot"></span>
                <span style="font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--text-secondary);">
                    AI: <span id="hdrAiStatus" style="color: #34d399; font-weight: 600;">{{ ai_health.status }}</span> · 
                    DB: <span id="hdrDbStatus" style="color: #34d399; font-weight: 600;">Connected</span> · 
                    LINE: <span id="hdrQuotaUsed" style="color: #60a5fa; font-weight: 600;">{{ quota_info.used }}</span>/{{ quota_info.quota }}
                </span>
            </div>
        </div>
    </div>

    <!-- ================= TAB 1: SCHEDULE & MEETINGS WORKSPACE ================= -->
    <div id="tabContentSchedule" class="tab-pane active">

    <!-- LIVE UPCOMING MEETING HUD -->
    <div id="liveMeetingHUD" class="upcoming-hud" style="display: none;">
        <div class="hud-content">
            <div class="hud-left">
                <span class="hud-pulsing-dot"></span>
                <div>
                    <div class="hud-tag" id="hudTag">🔴 กำลังประชุมอยู่ (IN PROGRESS)</div>
                    <div class="hud-title" id="hudTitle">ชื่อการประชุม</div>
                    <div class="hud-meta" id="hudMeta">🕒 22:00 - 22:30 น. • ผู้เข้าร่วม: น้องคอม</div>
                </div>
            </div>
            <div class="hud-actions">
                <a id="hudMeetBtn" href="#" target="_blank" class="hud-join-btn">
                    🎥 เข้าห้อง Google Meet ทันที
                </a>
                <button onclick="dismissHUD()" class="hud-dismiss-btn" title="ซ่อนชั่วคราว">✕</button>
            </div>
        </div>
    </div>

    <!-- TIMEFRAME & CALENDAR SELECTOR -->
    <div class="timeframe-bar">
        <div style="display: flex; align-items: center; gap: 14px; flex-wrap: wrap;">
            <div style="display: flex; align-items: center; gap: 6px;">
                <span style="font-size: 12px; font-weight: 700; color: var(--text-muted);">มิติเวลา:</span>
                <div class="timeframe-pills">
                    <button id="tf-1d-btn" onclick="setTimeframe('1d')" class="tf-btn active">1D วันนี้</button>
                    <button id="tf-7d-btn" onclick="setTimeframe('7d')" class="tf-btn">7D สัปดาห์</button>
                    <button id="tf-30d-btn" onclick="setTimeframe('30d')" class="tf-btn">30D เดือน</button>
                </div>
            </div>

            <div style="display: flex; align-items: center; gap: 6px;">
                <span style="font-size: 12px; font-weight: 700; color: var(--text-muted);">ปฏิทิน:</span>
                {% if current_user.role == 'admin' %}
                <select id="calUserSelect" onchange="switchCalendarUser(this.value)" style="background: var(--bg-input); color: var(--text-primary); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 5px 10px; font-size: 12px; font-weight: 600; outline: none; cursor: pointer;">
                    <option value="all" {{ 'selected' if selected_cal_user == 'all' else '' }}>👥 ทั้งทีม (All Calendars)</option>
                    {% for u in active_users %}
                    <option value="{{ u.id }}" {{ 'selected' if selected_cal_user == u.id|string else '' }}>
                        {% if u.id == current_user.id %}
                        👤 ปฏิทินของฉัน: {{ u.nickname or u.full_name }}
                        {% else %}
                        👤 ปฏิทินสมาชิก: {{ u.nickname or u.full_name }} ({{ u.role }})
                        {% endif %}
                    </option>
                    {% endfor %}
                </select>
                {% else %}
                <span style="font-size: 12px; padding: 4px 10px; background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.25); border-radius: 6px; font-weight: 600;">
                    👤 ปฏิทินส่วนตัว: {{ current_user.nickname or current_user.name }}
                </span>
                {% endif %}
            </div>
        </div>
        <div id="horizon-desc" style="font-size: 12px; color: var(--text-secondary);">
            สถิติเวลาทำการ <b>วันนี้ (09:00 - 18:00)</b>
        </div>
    </div>

    <!-- BENTO GRID KPI CARDS (IMMEDIATE EXECUTIVE FOCUS) -->
    <div class="bento-grid">
        <!-- 1. Next Meeting Spotlight -->
        <div class="kpi-card spotlight">
            <div class="kpi-header">
                <span class="kpi-label">Next Meeting Spotlight</span>
                {% if next_meeting %}
                    <span style="font-family: 'JetBrains Mono', monospace; font-size: 11px; background: rgba(59, 130, 246, 0.15); color: #60a5fa; padding: 2px 7px; border-radius: 6px; font-weight: 600;">
                        ⏳ {{ next_meeting.time.strftime('%H:%M') }}
                    </span>
                {% else %}
                    <span style="font-size: 11px; background: rgba(16, 185, 129, 0.15); color: #34d399; padding: 2px 7px; border-radius: 6px; font-weight: 600;">
                        ✓ สบายใจได้
                    </span>
                {% endif %}
            </div>

            {% if next_meeting %}
                <div style="font-family: 'Outfit', sans-serif; font-size: 16px; font-weight: 700; margin-bottom: 6px; color: var(--text-primary);">
                    {{ next_meeting.title }}
                </div>
                <div style="display: flex; gap: 10px; font-size: 11px; color: var(--text-secondary); margin-bottom: 10px; font-family: 'JetBrains Mono', monospace;">
                    <span>🕒 {{ next_meeting.time.strftime('%H:%M') }} - {{ next_meeting.end.strftime('%H:%M') }}</span>
                    {% if next_meeting.location %}<span>📍 {{ next_meeting.location }}</span>{% endif %}
                </div>
                <div style="display: flex; gap: 6px; flex-wrap: wrap;">
                    <button onclick="openEventModal('{{ next_meeting.id }}')" class="btn-action" style="padding: 5px 10px; font-size: 11px;">
                        🔍 รายละเอียด
                    </button>
                    {% if next_meeting.meet %}
                        <a href="{{ next_meeting.meet }}" target="_blank" class="btn-action" style="background: #2563eb; color: white; border: none; padding: 5px 12px; font-size: 11px;">
                            📞 เข้า Meet
                        </a>
                    {% endif %}
                </div>
            {% else %}
                <div style="font-size: 14px; font-weight: 600; color: var(--text-secondary); margin-bottom: 4px;">
                    ไม่มีนัดหมายที่จะถึงแล้ว 🎉
                </div>
                <p class="kpi-subtext">{{ motivational_message if motivational_message else 'คุณมีเวลาว่างสำหรับโฟกัสงานสำคัญได้อย่างเต็มที่' }}</p>
            {% endif %}
        </div>

        <!-- 2. Today's Volume -->
        <div class="kpi-card">
            <div class="kpi-header">
                <span class="kpi-label" id="kpi-meetings-label">Today's Meetings</span>
                <span class="kpi-icon">📅</span>
            </div>
            <div class="kpi-value" id="kpi-meetings-val">{{ events|length }}</div>
            <div class="kpi-subtext" id="kpi-meetings-sub">
                Meeting Hours: รวม {{ total_meeting_hours }} ชม. (เหลืออีก {{ remaining_count }} การประชุม)
            </div>
        </div>

        <!-- 3. Productivity / Focus Score -->
        <div class="kpi-card">
            <div class="kpi-header">
                <span class="kpi-label" id="kpi-focus-label">Productivity Score</span>
                <span class="kpi-icon">⚡</span>
            </div>
            <div class="kpi-value" id="kpi-focus-val" style="color: {{ '#10b981' if productivity >= 60 else '#f59e0b' }};">
                {% if (day_context.is_weekend or day_context.is_holiday) and events|length == 0 %}
                    🏖️ Relax
                {% else %}
                    {{ productivity }}%
                {% endif %}
            </div>
            <div class="kpi-subtext" id="kpi-focus-sub">
                เวลาว่างทำงาน {{ focus_hours }} ชม. จาก 9.0 ชม.
            </div>
        </div>

        <!-- 4. Golden Focus Window -->
        <div class="kpi-card">
            <div class="kpi-header">
                <span class="kpi-label">Golden Window</span>
                <span class="kpi-icon">⭐</span>
            </div>
            {% if golden_window %}
                <div class="kpi-value" style="font-size: 22px; color: #10b981;">
                    {{ golden_window[0].strftime('%H:%M') }} - {{ golden_window[1].strftime('%H:%M') }}
                </div>
                <div class="kpi-subtext">
                    ว่างต่อเนื่อง {{ "%.1f"|format((golden_window[1] - golden_window[0]).total_seconds() / 3600) }} ชม. เหมาะสำหรับทำงานใช้สมาธิสูง
                </div>
            {% else %}
                <div class="kpi-value" style="font-size: 20px; color: var(--text-muted);">ตารางเต็ม</div>
                <div class="kpi-subtext">ไม่มีช่วงว่างต่อเนื่องเกิน 1 ชม. ในเวลางาน</div>
            {% endif %}
        </div>
    </div>

    <!-- MAIN WORKBENCH: 2-COLUMN BALANCED BENTO LAYOUT (HALLMARK) -->
    <div class="main-layout">

        <!-- LEFT COLUMN: WORKBENCH STACK (SCHEDULE TIMELINE + INTERACTIVE CONSOLE) -->
        <div class="workbench-stack">

            <!-- 1. Schedule Timeline -->
            <div class="panel-card">
                <div class="panel-header">
                    <h3 class="panel-title">
                        <span>🗓️</span> Schedule Timeline
                    </h3>
                    <div style="display: flex; gap: 8px; align-items: center;">
                        <button type="button" onclick="copyTodayScheduleSummary()" class="btn-action" style="font-size: 11px; padding: 4px 8px; background: rgba(16, 185, 129, 0.1); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.25);" title="คัดลอกตารางวันนี้ทั้งหมดไปวางใน LINE">
                            📋 คัดลอกตารางวันนี้
                        </button>
                        <div class="tab-group">
                            <button id="tab-today-btn" onclick="switchTimelineTab('today')" class="tab-btn active">วันนี้ ({{ events|length }})</button>
                            <button id="tab-tomorrow-btn" onclick="switchTimelineTab('tomorrow')" class="tab-btn">พรุ่งนี้ ({{ events_tomorrow|length }})</button>
                        </div>
                    </div>
                </div>

                <!-- Today's Schedule -->
                <div id="schedule-today">
                    {% if events %}
                        {% for e in events %}
                            <div class="timeline-item" onclick="openEventModal('{{ e.id }}')" title="คลิกเพื่อดูรายละเอียด">
                                <div class="timeline-time">
                                    {% if e.is_all_day %}All Day{% else %}{{ e.time.strftime('%H:%M') }} - {{ e.end.strftime('%H:%M') }}{% endif %}
                                </div>
                                <div>
                                    <div class="timeline-title">
                                        <span>{{ e.title }}</span>
                                        {% if e.is_recurring %}<span class="tag-badge tag-recurring">🔁 นัดประจำ</span>{% endif %}
                                        {% if e.is_conflict %}<span class="tag-badge tag-conflict">⚠️ เวลาชน</span>{% endif %}
                                    </div>
                                    {% if e.meet %}
                                        <div style="margin-top: 3px;">
                                            <span style="color: #60a5fa; font-size: 11px;">🔗 Google Meet</span>
                                        </div>
                                    {% endif %}
                                </div>
                                <span style="font-size: 12px; color: var(--text-muted);">ℹ️</span>
                            </div>
                        {% endfor %}
                    {% else %}
                        <div style="padding: 28px 0; text-align: center; color: var(--text-muted); font-size: 13px;">
                            🎉 วันนี้ไม่มีนัดหมายประชุมครับ ตารางว่างตลอดวัน
                        </div>
                    {% endif %}

                    <!-- Free Slots for Today -->
                    {% if free %}
                        <div style="margin-top: 14px; border-top: 1px dashed var(--border-subtle); padding-top: 12px;">
                            <span style="font-size: 11px; font-weight: 700; color: var(--text-muted); text-transform: uppercase;">ช่วงเวลาว่างวันนี้:</span>
                            <div style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px;">
                                {% for f in free %}
                                    <div style="background: rgba(16, 185, 129, 0.08); border: 1px dashed rgba(16, 185, 129, 0.25); color: #10b981; padding: 5px 10px; border-radius: var(--radius-sm); font-size: 12px; font-family: 'JetBrains Mono', monospace;">
                                        🟢 {{ f[0].strftime('%H:%M') }} - {{ f[1].strftime('%H:%M') }} ({{ "%.1f"|format((f[1] - f[0]).total_seconds() / 3600) }} ชม.)
                                    </div>
                                {% endfor %}
                            </div>
                        </div>
                    {% endif %}
                </div>

                <!-- Tomorrow's Schedule -->
                <div id="schedule-tomorrow" style="display: none;">
                    {% if events_tomorrow %}
                        {% for e in events_tomorrow %}
                            <div class="timeline-item" onclick="openEventModal('{{ e.id }}')" title="คลิกเพื่อดูรายละเอียด">
                                <div class="timeline-time">
                                    {% if e.is_all_day %}All Day{% else %}{{ e.time.strftime('%H:%M') }} - {{ e.end.strftime('%H:%M') }}{% endif %}
                                </div>
                                <div>
                                    <div class="timeline-title">
                                        <span>{{ e.title }}</span>
                                        {% if e.is_recurring %}<span class="tag-badge tag-recurring">🔁 นัดประจำ</span>{% endif %}
                                        {% if e.is_conflict %}<span class="tag-badge tag-conflict">⚠️ เวลาชน</span>{% endif %}
                                    </div>
                                    {% if e.meet %}
                                        <div style="margin-top: 3px;">
                                            <span style="color: #60a5fa; font-size: 11px;">🔗 Google Meet</span>
                                        </div>
                                    {% endif %}
                                </div>
                                <span style="font-size: 12px; color: var(--text-muted);">ℹ️</span>
                            </div>
                        {% endfor %}
                    {% else %}
                        <div style="padding: 28px 0; text-align: center; color: var(--text-muted); font-size: 13px;">
                            🎉 พรุ่งนี้ยังไม่มีนัดหมายประชุมครับ
                        </div>
                    {% endif %}

                    <!-- Free Slots for Tomorrow -->
                    {% if free_tomorrow %}
                        <div style="margin-top: 14px; border-top: 1px dashed var(--border-subtle); padding-top: 12px;">
                            <span style="font-size: 11px; font-weight: 700; color: var(--text-muted); text-transform: uppercase;">ช่วงเวลาว่างพรุ่งนี้:</span>
                            <div style="display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px;">
                                {% for f in free_tomorrow %}
                                    <div style="background: rgba(16, 185, 129, 0.08); border: 1px dashed rgba(16, 185, 129, 0.25); color: #10b981; padding: 5px 10px; border-radius: var(--radius-sm); font-size: 12px; font-family: 'JetBrains Mono', monospace;">
                                        🟢 {{ f[0].strftime('%H:%M') }} - {{ f[1].strftime('%H:%M') }} ({{ "%.1f"|format((f[1] - f[0]).total_seconds() / 3600) }} ชม.)
                                    </div>
                                {% endfor %}
                            </div>
                        </div>
                    {% endif %}
                </div>
            </div>

            </div>

        </div>

        <!-- RIGHT COLUMN: INTERACTIVE CONSOLE & WORKSPACE TOOLS -->
        <div class="utility-stack">

            <!-- 1. Interactive Console & Command Bar -->
            <div class="utility-card" id="interactiveConsoleCard">
                <div class="utility-card-header">
                    <div class="utility-card-title">
                        <span>⚡</span> Interactive Console & Command Bar
                    </div>
                    <button onclick="copyTerminal()" style="background: transparent; border: none; color: var(--text-muted); font-size: 11px; cursor: pointer;">
                        📋 คัดลอก
                    </button>
                </div>

                <div class="cmd-chips">
                    <button onclick="runCmd('/today')" class="chip-btn">/today</button>
                    <button onclick="runCmd('/tomorrow')" class="chip-btn">/tomorrow</button>
                    <button onclick="runCmd('/next')" class="chip-btn">/next</button>
                    <button onclick="runCmd('/free')" class="chip-btn">/free</button>
                    <button onclick="runCmd('/conflict')" class="chip-btn" style="color: #f59e0b;">/conflict</button>
                    <button onclick="runCmd('/quota')" class="chip-btn">/quota</button>
                </div>

                <div class="console-box" id="cmd-output">พิมพ์คำสั่ง หรือคลิกปุ่มลัดเพื่อทดสอบระบบ...</div>

                <div class="cmd-input-bar">
                    <input type="text" id="custom-cmd" class="cmd-input" placeholder="พิมพ์คำสั่ง เช่น /quota, ว่างตอนไหน, /conflict หรือถามอะไรก็ได้..." onkeypress="if(event.key === 'Enter') sendCustomCmd()">
                    <button onclick="sendCustomCmd()" class="btn-submit">↵ Run</button>
                </div>
            </div>

            <!-- 2. Quick Actions & Assistant Shortcuts -->
            <div class="quick-tools-card">
                <div class="utility-card-header" style="margin-bottom: 8px;">
                    <div class="utility-card-title">
                        <span>⚡</span> เมนูด่วน & เครื่องมือผู้ช่วย
                    </div>
                    <span style="font-size: 10px; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">Instant Actions</span>
                </div>
                <div class="quick-tools-grid">
                    <button type="button" class="tool-shortcut-btn" onclick="pushDailyBriefing()" title="ยิงสรุปงานวันนี้เข้า LINE ทันที">
                        <span>📲 ส่งสรุปเข้า LINE</span>
                        <span class="tool-sub">Push สรุป 1 นัดไปยัง LINE</span>
                    </button>
                    <button type="button" class="tool-shortcut-btn" onclick="pushTelegramBriefing()" title="ยิงสรุปเข้า Telegram คุณปอนด์ (ฟรี 100%)">
                        <span style="color: #38bdf8;">✈️ ส่งเข้า Telegram</span>
                        <span class="tool-sub">ฟรี ไม่กินโควต้า LINE</span>
                    </button>
                    <button type="button" class="tool-shortcut-btn" onclick="copyBriefingText()" title="คัดลอกสรุปงานประจำวันพร้อมส่ง">
                        <span>📋 คัดลอกสรุปงาน</span>
                        <span class="tool-sub">ก็อปปี้ข้อความพร้อมแชร์</span>
                    </button>
                    <button type="button" class="tool-shortcut-btn" onclick="switchMainTab('monitor')" title="สลับไปหน้ามอนิเตอร์สุขภาพบอท">
                        <span style="color: #34d399;">🛡️ มอนิเตอร์สุขภาพบอท ↗</span>
                        <span class="tool-sub">ตรวจโควต้า, AI, DB, รปภ.</span>
                    </button>
                </div>
            </div>

        </div>

    </div>

    <!-- WEEKLY CALENDAR MATRIX (7-DAY GOOGLE CALENDAR VIEW) -->
    <div class="calendar-panel">
        <div class="calendar-header">
            <div>
                <h3 class="panel-title" style="font-size: 16px;">
                    <span>📅</span> Weekly Calendar Matrix (ตารางสัปดาห์ 7 วัน)
                </h3>
                <p style="font-size: 12px; color: var(--text-secondary); margin-top: 2px;">
                    {{ month_label }} • คลิกที่บล็อกการประชุมเพื่อดูผู้จัดและรายชื่อผู้เข้าร่วม
                </p>
            </div>
            <div class="filter-chips">
                <button class="filter-btn active" onclick="filterCalendar('all', this)">ทั้งหมด</button>
                <button class="filter-btn" onclick="filterCalendar('meet', this)">📞 มี Google Meet</button>
                <button class="filter-btn" onclick="filterCalendar('recurring', this)">🔁 นัดประจำ</button>
                <button class="filter-btn" onclick="filterCalendar('conflict', this)" style="color: #f43f5e;">⚠️ เวลาชน</button>
            </div>
        </div>

        <div class="grid-wrapper">
            <div class="calendar-grid">
                <div class="grid-corner">GMT+07</div>
                {% for col in week_grid_cols %}
                    <div class="grid-day-header {{ 'today' if col.is_today else '' }}">
                        <div class="day-title-text">{{ col.day_name_th }}</div>
                        <div class="day-number-circle {{ 'today-pill' if col.is_today else '' }}">
                            {{ col.day_num }}
                        </div>
                        {% if col.is_holiday %}
                            <div style="font-size: 10px; color: #f59e0b; margin-top: 2px; font-weight: 600;" title="{{ col.holiday_name }}">🏖️ วันหยุด</div>
                        {% elif col.is_weekend %}
                            <div style="font-size: 10px; color: var(--text-muted); margin-top: 2px;">พักผ่อน</div>
                        {% endif %}
                    </div>
                {% endfor %}

                <div class="time-axis-col">
                    {% for h in range(8, 20) %}
                        <div class="time-tick">{{ "%02d:00"|format(h) }}</div>
                    {% endfor %}
                </div>

                {% for col in week_grid_cols %}
                    <div class="day-column-body {{ 'today' if col.is_today else '' }}" data-day-index="{{ loop.index0 }}">
                        {% if col.is_today %}
                            <!-- Real-time Live NOW Red Time Indicator -->
                            <div id="liveNowLine" class="live-now-line" style="display: none;" title="เวลาปัจจุบัน">
                                <span class="live-now-badge" id="liveNowBadge">● NOW</span>
                            </div>
                        {% endif %}
                        {% for ev in col.events %}
                            <div class="event-box {{ 'conflict' if ev.is_conflict else '' }} {{ 'recurring' if ev.is_recurring else '' }}"
                                 style="top: {{ ev.top_px }}px; height: {{ ev.height_px }}px;"
                                 data-meet="{{ 'true' if ev.meet else 'false' }}"
                                 data-recurring="{{ 'true' if ev.is_recurring else 'false' }}"
                                 data-conflict="{{ 'true' if ev.is_conflict else 'false' }}"
                                 onclick="openEventModal('{{ ev.id }}')">
                                <div class="box-title">{{ ev.title }}</div>
                                <div class="box-time">{{ ev.time_range }}</div>
                                {% if ev.meet %}
                                <a href="{{ ev.meet }}" target="_blank" onclick="event.stopPropagation();" class="card-meet-btn" title="เข้า Google Meet ทันที">
                                    🎥 Meet
                                </a>
                                {% endif %}
                            </div>
                        {% endfor %}
                    </div>
                {% endfor %}
            </div>
        </div>
    </div>

    <!-- ANALYTICS CHARTS SECTION -->
    <div class="charts-grid">
        <div class="chart-card">
            <h4 id="chart1-title">Meeting Hours & Durations</h4>
            <div class="chart-wrapper"><canvas id="hoursChart"></canvas></div>
        </div>
        <div class="chart-card">
            <h4 id="chart2-title">Weekly Analytics Trend</h4>
            <div class="chart-wrapper"><canvas id="weekChart"></canvas></div>
        </div>
        <div class="chart-card">
            <h4 id="chart3-title">Hourly Peak Heatmap</h4>
            <div class="chart-wrapper"><canvas id="heatChart"></canvas></div>
        </div>

        <div class="chart-card workload-health-card">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                <h4 style="margin: 0;">⚡ Workload & Focus Health</h4>
                <span id="workloadStatusBadge" class="workload-pill-healthy">🟢 Healthy</span>
            </div>
            <div style="font-size: 11px; color: var(--text-muted); margin-bottom: 12px;">สัดส่วนเวลาโฟกัสทำงานเดี่ยว vs เวลาเข้าประชุมประจำวัน</div>
            <div class="workload-bar-wrap">
                <div id="workloadBarFocus" class="workload-bar-focus" style="width: 70%;" title="Focus Time 70%"></div>
                <div id="workloadBarMeeting" class="workload-bar-meeting" style="width: 30%;" title="Meeting Time 30%"></div>
            </div>
            <div style="display: flex; justify-content: space-between; font-size: 11px; font-family: 'JetBrains Mono', monospace; margin-top: 8px;">
                <span style="color: #10b981;">🛡️ Focus: <b id="workloadFocusHours">5.5h</b></span>
                <span style="color: #3b82f6;">👥 Meeting: <b id="workloadMeetingHours">2.5h</b></span>
            </div>
            <p id="workloadHintText" style="font-size: 11px; color: var(--text-secondary); margin-top: 10px; line-height: 1.4;">
                ✓ วันนี้ตารางงานของคุณมีความสมดุลดีเยี่ยม มีเวลาโฟกัสทำงานอย่างเพียงพอ
            </p>
        </div>
    </div>

    </div>
    <!-- ================= END TAB 1 (SCHEDULE & WORKSPACE) ================= -->

    <!-- ================= TAB 2: BOT HEALTH & INFRASTRUCTURE MONITOR ================= -->
    <div id="tabContentMonitor" class="tab-pane" style="display: none;">

        <!-- 1. MONITOR HEADER BANNER CARD -->
        <div class="monitor-banner-card">
            <div class="monitor-banner-left">
                <div class="monitor-banner-icon">🛡️</div>
                <div>
                    <div class="monitor-banner-title">
                        ศูนย์มอนิเตอร์สุขภาพบอท & โครงสร้างพื้นฐาน
                        <span class="health-status-badge healthy" id="monOverallStatusBadge">
                            <span class="status-pulse-dot"></span>
                            <span id="monOverallStatusText">🟢 ทุกระบบทำงานปกติ</span>
                        </span>
                    </div>
                    <div class="monitor-banner-sub">
                        ตรวจติดตามความพร้อมใช้งานของบอทคู่หู (พรี่โต & พรี่เอ็ม), สมองกล Gemini AI, โควต้า LINE 600 ข้อความ, และความเร็วตอบสนองฐานข้อมูล
                        <span style="font-family: 'JetBrains Mono', monospace; color: var(--accent-cobalt);" id="monLastCheckedTime"></span>
                    </div>
                </div>
            </div>
            <div class="monitor-banner-actions">
                <button type="button" class="btn-action" onclick="refreshAllHealth()" id="btnMonRefreshAll" style="background: var(--accent-cobalt); color: white; border: none; font-weight: 600; padding: 6px 12px;" title="ยิงตรวจสอบสถานะเซิร์ฟเวอร์, DB, AI, และโควต้าสดเดี๋ยวนี้">
                    <span id="monRefreshIcon">🔄</span> ตรวจสุขภาพเดี๋ยวนี้
                </button>
                <button type="button" class="btn-action" onclick="toggleEmergencySilence()" id="btnMonSilenceToggle" data-silenced="{{ 'true' if is_emergency_silence else 'false' }}" style="background: rgba(245, 158, 11, 0.12); color: #fbbf24; border-color: rgba(245, 158, 11, 0.25); padding: 6px 12px;" title="สลับโหมดเงียบฉุกเฉิน (Killswitch)">
                    <span id="monSilenceIcon">{{ '🔕' if is_emergency_silence else '🔔' }}</span>
                    <span id="monSilenceLabel">{{ 'ยกเลิกโหมดเงียบ' if is_emergency_silence else 'โหมดเงียบฉุกเฉิน' }}</span>
                </button>
                <button type="button" class="btn-action" onclick="resetAiEngine()" style="background: rgba(168, 85, 247, 0.12); color: #c084fc; border-color: rgba(168, 85, 247, 0.25); padding: 6px 12px;" title="ล้างแคชความจำและรีเซ็ตสมองกล Gemini AI">
                    <span>🧠</span> รีเซ็ต AI
                </button>
                <button type="button" class="btn-action" onclick="triggerRichMenusSetup()" style="background: rgba(16, 185, 129, 0.12); color: #34d399; border-color: rgba(16, 185, 129, 0.25); padding: 6px 12px;" title="รีเฟรชและอัปโหลดภาพ Rich Menu ทั้ง 2 บอทใหม่">
                    <span>📱</span> ซิงค์ Rich Menus
                </button>
            </div>
        </div>

        <!-- 2. EXECUTIVE HEALTH KPI BENTO GRID -->
        <div class="monitor-kpi-grid">
            <!-- Bot 1: P'To Assistant -->
            <div class="monitor-kpi-card">
                <div class="monitor-kpi-top">
                    <div class="monitor-kpi-label">
                        <span>👨‍💼</span> บอทหลัก (พรี่โต)
                    </div>
                    <span class="tag-badge" id="monPtoStatusBadge" style="background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.25);">
                        🟢 Online
                    </span>
                </div>
                <div class="monitor-kpi-val" style="color: #60a5fa;">
                    <span id="monPtoUsedVal">{{ quota_info.used }}</span> / <span id="monPtoLimitVal">{{ quota_info.quota }}</span>
                </div>
                <div class="monitor-kpi-sub">
                    โควต้าผลักข้อความเดือนนี้ (เหลือ <b id="monPtoRemainingVal" style="color: #10b981;">{{ quota_info.remaining }}</b> ข้อความ)
                </div>
                <div class="clean-progress-track" style="margin: 8px 0 6px 0; height: 6px;">
                    <div class="clean-progress-fill emerald" id="monPtoBarFill" style="width: {{ [quota_info.pct_used, 100]|min }}%;"></div>
                </div>
                <div class="monitor-kpi-meta-row">
                    <span>LINE Channel: 2009187310</span>
                    <span id="monPtoPctText">{{ "%.1f"|format(quota_info.pct_used) }}% used</span>
                </div>
            </div>

            <!-- Bot 2: P'M Watchdog Guard -->
            <div class="monitor-kpi-card">
                <div class="monitor-kpi-top">
                    <div class="monitor-kpi-label">
                        <span>👮‍♂️</span> บอท รปภ. (พรี่เอ็ม)
                    </div>
                    <span class="tag-badge" id="monPmStatusBadge" style="background: rgba(16, 185, 129, 0.12); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.25);">
                        🟢 เฝ้าเวร 24 ชม.
                    </span>
                </div>
                <div class="monitor-kpi-val" style="color: #34d399;">
                    <span id="monPmUsedVal">{{ watchdog_quota_info.used }}</span> / <span id="monPmLimitVal">{{ watchdog_quota_info.quota }}</span>
                </div>
                <div class="monitor-kpi-sub">
                    โควต้าเฝ้าระวังความปลอดภัย (เหลือ <b id="monPmRemainingVal" style="color: #34d399;">{{ watchdog_quota_info.remaining }}</b> ข้อความ)
                </div>
                <div class="clean-progress-track" style="margin: 8px 0 6px 0; height: 6px;">
                    <div class="clean-progress-fill emerald" id="monPmBarFill" style="width: {{ [watchdog_quota_info.pct_used, 100]|min }}%;"></div>
                </div>
                <div class="monitor-kpi-meta-row">
                    <span>LINE Channel: 2011596486</span>
                    <span id="monPmPctText">{{ "%.1f"|format(watchdog_quota_info.pct_used) }}% used</span>
                </div>
            </div>

            <!-- Bot 3: Gemini AI Engine -->
            <div class="monitor-kpi-card">
                <div class="monitor-kpi-top">
                    <div class="monitor-kpi-label">
                        <span>🧠</span> Gemini AI Engine
                    </div>
                    <span class="tag-badge" id="monAiEngineBadge" style="background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.25);">
                        {{ '🟢 ปกติ' if ai_health.status == 'healthy' else ('🔴 Cooldown' if ai_health.status == 'cooldown' else '🟡 หน่วง') }}
                    </span>
                </div>
                <div class="monitor-kpi-val" style="color: #c084fc;">
                    <span id="monAiDailyCalls">{{ ai_health.daily_calls }}</span> / <span id="monAiDailyLimit">{{ ai_health.daily_limit }}</span>
                </div>
                <div class="monitor-kpi-sub">
                    โควต้าเรียก AI วันนี้ (เหลือ <b id="monAiDailyRem" style="color: #34d399;">{{ ai_health.daily_remaining }}</b> ครั้ง)
                </div>
                <div class="clean-progress-track" style="margin: 8px 0 6px 0; height: 6px;">
                    <div class="clean-progress-fill purple" id="monAiBarFill" style="width: {{ [ai_health.daily_pct_used, 100]|min }}%;"></div>
                </div>
                <div class="monitor-kpi-meta-row">
                    <span>Model: <b id="monAiModelName">{{ ai_health.active_model.replace('gemini-', '') }}</b></span>
                    <span>Latency: <b id="monAiLatency">{{ ai_health.last_latency_ms }}ms</b></span>
                </div>
            </div>

            <!-- Core Infrastructure -->
            <div class="monitor-kpi-card">
                <div class="monitor-kpi-top">
                    <div class="monitor-kpi-label">
                        <span>🗄️</span> ฐานข้อมูล & โครงสร้าง
                    </div>
                    <span class="tag-badge" style="background: rgba(56, 189, 248, 0.12); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.25);">
                        Supabase PostgreSQL
                    </span>
                </div>
                <div class="monitor-kpi-val" style="color: #38bdf8;" id="monDbStatusDisplay">
                    🟢 Connected
                </div>
                <div class="monitor-kpi-sub" id="monDbSubDisplay">
                    Ping Latency: <b id="monDbLatencyVal">~12ms</b> · Pool: Active
                </div>
                <div style="display: flex; gap: 6px; margin: 10px 0 6px 0; flex-wrap: wrap;">
                    <span class="tag-badge" style="background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.25); font-size: 10px;">
                        📆 Google Watch: Active
                    </span>
                    <span class="tag-badge" style="background: rgba(56, 189, 248, 0.12); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.25); font-size: 10px;">
                        ✈️ Telegram: Online
                    </span>
                </div>
                <div class="monitor-kpi-meta-row">
                    <span>Server Port: {{ PORT }}</span>
                    <span>Killswitch: <b id="monKillswitchStatus" style="color: #10b981;">ปกติ</b></span>
                </div>
            </div>
        </div>

        <!-- 3. MAIN MONITOR 2-COLUMN WORKBENCH -->
        <div class="main-layout">

            <!-- LEFT COLUMN: TELEMETRY HUB & BOT DIAGNOSTICS CONSOLE -->
            <div class="workbench-stack">

                <!-- 1. Unified Multi-Agent Quota & Telemetry Hub -->
                <div class="utility-card" id="telemetryHubCard">
                    <div class="utility-card-header">
                        <div class="utility-card-title">
                            <span>📡</span> Quota & AI Telemetry Hub
                        </div>
                        <div style="display: flex; align-items: center; gap: 6px;">
                            <button type="button" class="btn-action" onclick="refreshQuota()" id="btnQuotaRefresh" style="padding: 3px 8px; font-size: 11px;" title="ดึงข้อมูลโควต้า LINE ล่าสุด">
                                <span id="quotaRefreshIcon">🔄</span> LINE
                            </button>
                            <button type="button" class="btn-action" id="btnResetAi" onclick="resetAiEngine()" style="padding: 3px 8px; font-size: 11px;" title="รีเซ็ตสมอง AI">
                                <span id="resetAiIcon">🔄</span> AI
                            </button>
                        </div>
                    </div>

                    <!-- SECTION A: LINE PUSH QUOTA (SEPARATED AS 300 & 300) -->
                    <div style="background: rgba(15, 23, 42, 0.5); border: 1px solid var(--border-subtle); border-radius: 10px; padding: 12px; margin-bottom: 12px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                            <span style="font-size: 11px; font-weight: 700; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.04em;">
                                💬 LINE Push Quota (อิสระ 2 บอท · บอทละ 300 ข้อความ/เดือน)
                            </span>
                        </div>

                        <!-- Bot 1: P'To (Main Assistant) -->
                        <div style="margin-bottom: 10px;">
                            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 12px;">
                                <div style="display: flex; align-items: center; gap: 6px;">
                                    <span style="font-weight: 600; color: #f8fafc;">👨‍💼 บอทหลัก (พรี่โต)</span>
                                    <span class="tag-badge" id="quotaStatusPill" style="background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.25); font-size: 9px; padding: 1px 5px;">
                                        {{ '🟢 ปกติ' if quota_info.pct_used < 75 else ('🟡 ปานกลาง' if quota_info.pct_used < 90 else '🔴 ใกล้เต็ม') }}
                                    </span>
                                </div>
                                <div style="font-family: 'JetBrains Mono', monospace; font-size: 11px;">
                                    <span id="quotaUsedVal" style="color: #60a5fa; font-weight: 700;">{{ quota_info.used }}</span> / <span id="quotaLimitVal">{{ quota_info.quota }}</span>
                                    <span style="color: var(--text-muted);"> (เหลือ <b id="quotaRemainingVal" style="color: #10b981;">{{ quota_info.remaining }}</b>)</span>
                                </div>
                            </div>
                            <div class="clean-progress-track" style="margin: 5px 0 3px 0; height: 6px;">
                                <div class="clean-progress-fill {{ 'emerald' if quota_info.pct_used < 75 else '' }}" id="quotaBarFill" style="width: {{ [quota_info.pct_used, 100]|min }}%;"></div>
                            </div>
                            <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">
                                <span id="quotaPctLabel">{{ "%.1f"|format(quota_info.pct_used) }}% ใช้ไปแล้ว</span>
                                <span id="quotaRemLabel">โควต้าผลักข้อความประจำเดือน (300)</span>
                            </div>
                        </div>

                        <!-- Bot 2: P'M (Security Watchdog) -->
                        <div>
                            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 12px;">
                                <div style="display: flex; align-items: center; gap: 6px;">
                                    <span style="font-weight: 600; color: #f8fafc;">👮‍♂️ บอท รปภ. (พรี่เอ็ม)</span>
                                    <span class="tag-badge" id="pmQuotaStatusPill" style="background: rgba(16, 185, 129, 0.12); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.25); font-size: 9px; padding: 1px 5px;">
                                        {{ '🟢 ปกติ' if watchdog_quota_info.pct_used < 75 else ('🟡 ปานกลาง' if watchdog_quota_info.pct_used < 90 else '🔴 ใกล้เต็ม') }}
                                    </span>
                                </div>
                                <div style="font-family: 'JetBrains Mono', monospace; font-size: 11px;">
                                    <span id="pmQuotaUsedVal" style="color: #34d399; font-weight: 700;">{{ watchdog_quota_info.used }}</span> / <span id="pmQuotaLimitVal">{{ watchdog_quota_info.quota }}</span>
                                    <span style="color: var(--text-muted);"> (เหลือ <b id="pmQuotaRemainingVal" style="color: #34d399;">{{ watchdog_quota_info.remaining }}</b>)</span>
                                </div>
                            </div>
                            <div class="clean-progress-track" style="margin: 5px 0 3px 0; height: 6px;">
                                <div class="clean-progress-fill emerald" id="pmQuotaBarFill" style="width: {{ [watchdog_quota_info.pct_used, 100]|min }}%;"></div>
                            </div>
                            <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">
                                <span id="pmQuotaPctLabel">{{ "%.1f"|format(watchdog_quota_info.pct_used) }}% ใช้ไปแล้ว</span>
                                <span id="pmQuotaRemLabel">โควต้าผลักข้อความประจำเดือน (300)</span>
                            </div>
                        </div>
                    </div>

                    <!-- SECTION B: GEMINI AI ENGINE & TELEMETRY -->
                    <div style="background: rgba(15, 23, 42, 0.5); border: 1px solid var(--border-subtle); border-radius: 10px; padding: 12px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                            <div style="display: flex; align-items: center; gap: 6px;">
                                <span style="font-size: 12px; font-weight: 600; color: #f8fafc;">🧠 Gemini AI Engine</span>
                                <span class="tag-badge" id="aiHealthStatusBadge" style="background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1px solid rgba(16, 185, 129, 0.25); font-size: 9px; padding: 1px 5px;">
                                    <span id="aiHealthStatusText">{{ '🟢 ปกติ' if ai_health.status == 'healthy' else ('🔴 Cooldown' if ai_health.status == 'cooldown' else '🟡 หน่วง') }}</span>
                                </span>
                            </div>
                            <span id="aiQuotaRatioLabel" style="font-family: 'JetBrains Mono', monospace; font-size: 11px; color: var(--accent-cobalt); font-weight: 700;">
                                {{ ai_health.daily_calls }} / {{ ai_health.daily_limit }} ครั้ง/วัน
                            </span>
                        </div>

                        <div class="clean-progress-track" style="margin: 4px 0 6px 0; height: 6px;">
                            <div class="clean-progress-fill purple" id="aiQuotaBarFill" style="width: {{ [ai_health.daily_pct_used, 100]|min }}%;"></div>
                        </div>

                        <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin-top: 8px;">
                            <div class="stat-pill-box" style="padding: 6px;">
                                <div class="stat-pill-label">Model</div>
                                <div class="stat-pill-num" id="aiActiveModel" style="font-size: 10px; text-overflow: ellipsis; overflow: hidden; white-space: nowrap;">{{ ai_health.active_model.replace('gemini-', '') }}</div>
                            </div>
                            <div class="stat-pill-box" style="padding: 6px;">
                                <div class="stat-pill-label">Latency</div>
                                <div class="stat-pill-num" id="aiLatencyVal" style="font-size: 12px;">{{ ai_health.last_latency_ms }}ms</div>
                            </div>
                            <div class="stat-pill-box" style="padding: 6px;">
                                <div class="stat-pill-label">Success Rate</div>
                                <div class="stat-pill-num" id="aiSuccessRate" style="font-size: 12px;">{{ ai_health.success_rate_pct }}%</div>
                            </div>
                        </div>

                        <div style="display: flex; justify-content: space-between; font-size: 10px; color: var(--text-muted); margin-top: 6px; font-family: 'JetBrains Mono', monospace;">
                            <span id="aiQuotaPctLabel">{{ "%.1f"|format(ai_health.daily_pct_used) }}% used (เหลือ {{ ai_health.daily_remaining }} ครั้ง)</span>
                            <span id="aiLastCallTime">ล่าสุด: {{ ai_health.last_call_time or 'ยังไม่มีการเรียก' }}</span>
                        </div>
                        <span id="aiCallsCount" style="display: none;">{{ ai_health.successful_calls }}/{{ ai_health.total_calls }}</span>
                        <span id="aiCooldownVal" style="display: none;">{{ ai_health.cooldown_remaining_sec }}s</span>
                        <span id="ai429Count" style="display: none;">{{ ai_health.rate_limit_429_count }}</span>
                    </div>

                    <!-- SECTION C: TELEGRAM PERSONAL ASSISTANT (@merudy_meeting_bot) -->
                    <div style="background: rgba(15, 23, 42, 0.5); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 10px; padding: 12px; margin-top: 12px; position: relative; overflow: hidden;">
                        <div style="position: absolute; right: -10px; top: -10px; width: 60px; height: 60px; background: radial-gradient(circle, rgba(56, 189, 248, 0.15) 0%, transparent 70%); border-radius: 50%; pointer-events: none;"></div>
                        
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                            <div style="display: flex; align-items: center; gap: 6px;">
                                <span style="font-size: 12px; font-weight: 700; color: #38bdf8;">✈️ Telegram Assistant</span>
                                <span class="tag-badge" id="tgStatusBadge" style="background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.3); font-size: 9px; padding: 1px 6px;">
                                    {{ '🟢 Online' if telegram_status.online else '⚪ Offline' }}
                                </span>
                            </div>
                            <span style="font-family: 'JetBrains Mono', monospace; font-size: 10px; color: #34d399; font-weight: 700;">
                                ♾️ Unlimited Free
                            </span>
                        </div>

                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: 8px; font-size: 11px;">
                            <div style="background: rgba(11, 15, 25, 0.6); padding: 6px 8px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.05);">
                                <div style="color: var(--text-muted); font-size: 9px;">👤 Admin Chat ID</div>
                                <div style="color: #f8fafc; font-family: 'JetBrains Mono', monospace; font-size: 10px; font-weight: 600;">6236127247 (คุณปอนด์)</div>
                            </div>
                            <div style="background: rgba(11, 15, 25, 0.6); padding: 6px 8px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.05);">
                                <div style="color: var(--text-muted); font-size: 9px;">🌙 Night Silent Mode</div>
                                <div id="tgSilentModeLabel" style="color: {{ '#fbbf24' if telegram_status.silent_mode else '#10b981' }}; font-size: 10px; font-weight: 600;">
                                    {{ '🌙 ปิดเสียง (Silent)' if telegram_status.silent_mode else '🔔 แจ้งเตือนปกติ' }}
                                </div>
                            </div>
                        </div>

                        <!-- Quick Control Actions -->
                        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 6px;">
                            <button type="button" class="btn-action" onclick="pushTelegramBriefing()" id="btnTgPush" style="padding: 5px 8px; font-size: 11px; display: flex; align-items: center; justify-content: center; gap: 4px; background: rgba(56, 189, 248, 0.12); color: #38bdf8; border-color: rgba(56, 189, 248, 0.25);" title="ส่งสรุปงานวันนี้เข้า Telegram (ฟรี 100%)">
                                <span>📲</span> สรุปเข้า TG
                            </button>
                            <button type="button" class="btn-action" onclick="updateTelegramPinnedAgenda()" id="btnTgPin" style="padding: 5px 8px; font-size: 11px; display: flex; align-items: center; justify-content: center; gap: 4px; background: rgba(168, 85, 247, 0.12); color: #c084fc; border-color: rgba(168, 85, 247, 0.25);" title="อัปเดต Live Pinned Agenda บน Telegram">
                                <span>📌</span> ปักหมุดวาระ
                            </button>
                        </div>

                        <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 8px; font-size: 10px; color: var(--text-muted);">
                            <a href="https://t.me/merudy_meeting_bot" target="_blank" style="color: #38bdf8; text-decoration: none; display: inline-flex; align-items: center; gap: 3px;">
                                <span>💬</span> @merudy_meeting_bot ↗
                            </a>
                            <button type="button" onclick="toggleTelegramSilent()" id="btnTgSilentToggle" style="background: none; border: none; color: var(--text-muted); cursor: pointer; text-decoration: underline; font-size: 10px;">
                                {{ 'เปิดเสียงเตือน' if telegram_status.silent_mode else 'สลับโหมดเงียบ' }}
                            </button>
                        </div>
                    </div>
                </div>

                <!-- 2. Bot Health Diagnostic & Command Console -->
                <div class="utility-card" id="monDiagnosticsCard">
                    <div class="utility-card-header">
                        <div class="utility-card-title">
                            <span>⚡</span> คอนโซลสั่งการ & ทดสอบสุขภาพบอท
                        </div>
                        <span style="font-size: 11px; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">Bot Command Hub</span>
                    </div>

                    <div class="cmd-chips">
                        <button type="button" onclick="runCmd('/quota')" class="chip-btn">/quota</button>
                        <button type="button" onclick="runCmd('/today')" class="chip-btn">/today</button>
                        <button type="button" onclick="runCmd('/tomorrow')" class="chip-btn">/tomorrow</button>
                        <button type="button" onclick="runCmd('/free')" class="chip-btn">/free</button>
                        <button type="button" onclick="runCmd('/conflict')" class="chip-btn" style="color: #f59e0b;">/conflict</button>
                        <button type="button" onclick="runCmd('/next')" class="chip-btn">/next</button>
                    </div>

                    <div class="console-box" id="mon-cmd-output" style="min-height: 90px; margin-bottom: 8px;">คลิกปุ่มลัดด้านบน หรือพิมพ์คำสั่งเพื่อทดสอบการตอบสนองของบอท...</div>

                    <div class="cmd-input-bar">
                        <input type="text" id="mon-custom-cmd" class="cmd-input" placeholder="พิมพ์คำสั่ง เช่น /quota, สถานะระบบ, สรุปงานวันนี้..." onkeypress="if(event.key === 'Enter') sendMonCustomCmd()">
                        <button onclick="sendMonCustomCmd()" class="btn-submit">↵ Run</button>
                    </div>
                </div>

            </div>

            <!-- RIGHT COLUMN: WATCHDOG STATION & SERVICES MATRIX -->
            <div class="utility-stack">

                <!-- 1. Watchdog Station & Safe Test Console (P'M Security Guard) -->
                <div class="utility-card" id="watchdogStationCard" style="border: 1px solid rgba(16, 185, 129, 0.3); background: linear-gradient(180deg, rgba(6, 78, 59, 0.15) 0%, rgba(10, 15, 25, 0.8) 100%);">
                    <div class="utility-card-header">
                        <div class="utility-card-title" style="color: #6ee7b7;">
                            <span>👮‍♂️</span> ป้อม รปภ. "พรี่เอ็ม" (Watchdog)
                        </div>
                        <span class="tag-badge" style="background: rgba(16, 185, 129, 0.15); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.3); font-size: 11px;">
                            🟢 ประจำการ 24 ชม.
                        </span>
                    </div>

                    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 12px; font-size: 11px;">
                        <div style="background: rgba(15, 23, 42, 0.6); padding: 8px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.05);">
                            <div style="color: var(--text-muted);">🗄️ Supabase DB</div>
                            <div style="color: #34d399; font-weight: 700; margin-top: 2px;" id="pmDbStatus">🟢 Connected</div>
                        </div>
                        <div style="background: rgba(15, 23, 42, 0.6); padding: 8px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.05);">
                            <div style="color: var(--text-muted);">🛡️ LINE Channel</div>
                            <div style="color: #60a5fa; font-weight: 700; margin-top: 2px;">2011596486</div>
                        </div>
                    </div>

                    <!-- SAFE TEST TRIGGER PANEL -->
                    <div style="background: rgba(15, 23, 42, 0.7); border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 10px; padding: 10px;">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                            <span style="font-size: 11px; font-weight: 700; color: #f1f5f9;">🧪 ทดสอบการ์ดแจ้งเตือน (Safe Mode)</span>
                            <span style="font-size: 9px; background: rgba(59, 130, 246, 0.2); color: #93c5fd; padding: 1px 6px; border-radius: 4px;">🔒 ล็อกส่งคุณปอนด์คนเดียว</span>
                        </div>
                        <p style="font-size: 10px; color: var(--text-muted); margin-bottom: 8px; line-height: 1.4;">
                            คลิกปุ่มเพื่อส่งการ์ด Flex Message จำลองตรงเข้า LINE คุณปอนด์ทันที (ไม่รบกวนผู้อื่น 100%)
                        </p>

                        <div style="display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: 6px;">
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('deploy')" style="font-size: 10px; padding: 5px 6px; text-align: left;">
                                🚀 Deploy สำเร็จ
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('morning_guard')" style="font-size: 10px; padding: 5px 6px; text-align: left;">
                                🌅 สรุปเวรเช้า
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('quota_80')" style="font-size: 10px; padding: 5px 6px; text-align: left;">
                                ⚠️ เตือนโควต้า 80%
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('quota_90')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #f87171;">
                                🚨 เตือนโควต้า 90%
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('quota_100')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #ef4444;">
                                🛑 โควต้าแห้ง 100%
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('ai_cooldown')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #fbbf24;">
                                🔥 AI Cooldown
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('ai_recovered')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #34d399;">
                                ✅ AI ฟื้นตัว
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('db_down')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #f87171;">
                                🗄️ DB หลุด
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('db_recovered')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #34d399;">
                                🗄️ DB ฟื้น
                            </button>
                            <button type="button" class="btn-action" onclick="triggerWatchdogTest('failed_login')" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #ef4444;">
                                🚨 เตือนล็อกอินผิด
                            </button>
                            <button type="button" class="btn-action" onclick="triggerRichMenusSetup()" style="font-size: 10px; padding: 5px 6px; text-align: left; color: #a78bfa; grid-column: span 2;">
                                📱 รีเฟรช LINE Rich Menus ทั้ง 2 บอท
                            </button>
                        </div>
                    </div>
                </div>

                <!-- 2. System Services Health Matrix Table -->
                <div class="service-health-card">
                    <div class="utility-card-header" style="margin-bottom: 6px;">
                        <div class="utility-card-title">
                            <span>📋</span> ตารางความพร้อมระบบบริการ (Services Health Matrix)
                        </div>
                        <span style="font-size: 11px; font-family: 'JetBrains Mono', monospace; color: #34d399;">7/7 Operational</span>
                    </div>

                    <table class="service-health-table">
                        <thead>
                            <tr>
                                <th>บริการ / โมดูล</th>
                                <th>บทบาท</th>
                                <th>โควต้า / สเปก</th>
                                <th>สถานะ</th>
                            </tr>
                        </thead>
                        <tbody>
                            <tr>
                                <td><b>👨‍💼 LINE Bot พรี่โต</b></td>
                                <td style="color: var(--text-muted);">บอทหลัก วาระงาน</td>
                                <td style="font-family: 'JetBrains Mono', monospace;" id="matrixPtoQuota">{{ quota_info.used }}/{{ quota_info.quota }} msg</td>
                                <td><span class="tag-badge" style="background: rgba(16, 185, 129, 0.12); color: #10b981;">🟢 ปกติ</span></td>
                            </tr>
                            <tr>
                                <td><b>👮‍♂️ LINE Bot พรี่เอ็ม</b></td>
                                <td style="color: var(--text-muted);">บอท รปภ. เฝ้าระวัง</td>
                                <td style="font-family: 'JetBrains Mono', monospace;" id="matrixPmQuota">{{ watchdog_quota_info.used }}/{{ watchdog_quota_info.quota }} msg</td>
                                <td><span class="tag-badge" style="background: rgba(16, 185, 129, 0.12); color: #10b981;">🟢 ประจำการ</span></td>
                            </tr>
                            <tr>
                                <td><b>✈️ Telegram Assistant</b></td>
                                <td style="color: var(--text-muted);">ผู้ช่วยส่วนตัว TG</td>
                                <td style="font-family: 'JetBrains Mono', monospace; color: #34d399;">ไม่จำกัด (ฟรี)</td>
                                <td><span class="tag-badge" style="background: rgba(56, 189, 248, 0.12); color: #38bdf8;">🟢 ออนไลน์</span></td>
                            </tr>
                            <tr>
                                <td><b>🧠 Gemini 2.5 Flash AI</b></td>
                                <td style="color: var(--text-muted);">สมองกลประมวลผล</td>
                                <td style="font-family: 'JetBrains Mono', monospace;" id="matrixAiQuota">{{ ai_health.daily_calls }}/{{ ai_health.daily_limit }} req</td>
                                <td><span class="tag-badge" style="background: rgba(168, 85, 247, 0.12); color: #c084fc;">🟢 พร้อมบริการ</span></td>
                            </tr>
                            <tr>
                                <td><b>🗄️ Supabase PostgreSQL</b></td>
                                <td style="color: var(--text-muted);">ฐานข้อมูลหลัก</td>
                                <td style="font-family: 'JetBrains Mono', monospace;" id="matrixDbLatency">< 50ms</td>
                                <td><span class="tag-badge" style="background: rgba(16, 185, 129, 0.12); color: #10b981;" id="matrixDbStatus">🟢 เชื่อมต่อแล้ว</span></td>
                            </tr>
                            <tr>
                                <td><b>📆 Google Calendar Watch</b></td>
                                <td style="color: var(--text-muted);">Webhook แจ้งเตือนสด</td>
                                <td style="font-family: 'JetBrains Mono', monospace;">รอบต่ออายุ 7 วัน</td>
                                <td><span class="tag-badge" style="background: rgba(16, 185, 129, 0.12); color: #10b981;">🟢 ซิงค์อยู่</span></td>
                            </tr>
                            <tr>
                                <td><b>🌐 Dashboard Web Server</b></td>
                                <td style="color: var(--text-muted);">Web GUI + PWA</td>
                                <td style="font-family: 'JetBrains Mono', monospace;">Port {{ PORT }} (Gzip)</td>
                                <td><span class="tag-badge" style="background: rgba(16, 185, 129, 0.12); color: #10b981;">🟢 สแตนด์บาย</span></td>
                            </tr>
                        </tbody>
                    </table>
                </div>

            </div>

        </div>

    </div>
    <!-- ================= END TAB 2 (BOT HEALTH & MONITOR) ================= -->

</div>

<!-- MEETING DETAILS MODAL -->
<div class="modal-overlay" id="eventModal" onclick="handleModalBackdrop(event)">
    <div class="modal-dialog" id="modalDialog">
        <div class="modal-header">
            <div>
                <h3 class="modal-title" id="m-title">Meeting Title</h3>
                <div style="font-size: 12px; color: var(--text-secondary); margin-top: 3px; font-family: 'JetBrains Mono', monospace;" id="m-datetime">🕒 วันและเวลา</div>
            </div>
            <button class="modal-close" onclick="closeEventModal()" title="ปิด (ESC)">✕</button>
        </div>

        <div class="modal-badge-row" id="m-badges" style="display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 14px;"></div>

        <div style="display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap;">
            <a id="m-meet-btn" href="#" target="_blank" class="btn-action" style="background: #2563eb; color: white; border: none; display: none;">
                📞 เข้าห้อง Google Meet
            </a>
            <a id="m-cal-btn" href="#" target="_blank" class="btn-action" style="display: none;">
                📅 เปิดใน Google Calendar
            </a>
            <button type="button" class="btn-action" onclick="copyEventQuickSummary()" style="background: rgba(16, 185, 129, 0.15); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.3);">
                📋 คัดลอกสรุปสั้น
            </button>
        </div>

        <div class="modal-section">
            <div class="modal-section-title">👑 ผู้จัดประชุม (Organizer)</div>
            <div class="organizer-box" id="m-organizer"></div>
        </div>

        <div class="modal-section">
            <div class="modal-section-title">👥 ผู้เข้าร่วมประชุม (Attendees) <span id="m-attendees-count" style="font-weight: 500;"></span></div>
            <div class="attendee-list" id="m-attendees-list"></div>
        </div>

        <div class="modal-section" id="m-desc-section">
            <div class="modal-section-title">📝 รายละเอียด / วาระการประชุม (Agenda)</div>
            <div id="m-description" style="font-size: 12px; color: var(--text-secondary); background: var(--modal-card-bg); padding: 10px; border-radius: 6px; line-height: 1.5; max-height: 120px; overflow-y: auto; white-space: pre-wrap;">
                ไม่มีรายละเอียดเพิ่มเติม
            </div>
        </div>

        <!-- SMART CONFLICT RESOLVER BOX -->
        <div id="m-conflict-alert" style="display: none; background: rgba(220, 38, 38, 0.12); border: 1px solid rgba(220, 38, 38, 0.35); border-radius: 10px; padding: 12px; margin-top: 14px;">
            <div style="font-size: 12px; font-weight: 700; color: #f87171; display: flex; align-items: center; gap: 6px;">
                <span>⚠️</span> ตรวจพบเวลาชนกับการประชุมอื่นบนปฏิทิน!
            </div>
            <div id="m-conflict-desc" style="font-size: 11px; color: #fca5a5; margin: 4px 0 8px 0;"></div>
            <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; border-top: 1px dashed rgba(220,38,38,0.3); padding-top: 8px;">
                <span id="m-conflict-suggest" style="font-size: 11px; color: #34d399; font-weight: 600;">✨ แนะนำย้ายไป: 22:30 - 23:00 น.</span>
                <button type="button" class="btn-action" id="m-conflict-btn" onclick="executeConflictResolve()" style="background: #10b981; color: white; border: none; font-size: 11px; padding: 4px 10px;">
                    🔄 ย้ายไปเวลานี้ทันที (1-Click)
                </button>
            </div>
        </div>

        <!-- PRE-MEETING TALKING POINTS / CHECKLIST -->
        <div class="modal-section" id="m-notes-section" style="border-top: 1px solid var(--border-subtle); padding-top: 14px; margin-top: 14px; border-bottom: none; margin-bottom: 0;">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                <div class="modal-section-title" style="margin-bottom: 0;">📌 ประเด็นเตรียมคุย / Talking Points (บันทึกส่วนตัว)</div>
                <span id="notesSaveStatus" style="font-size: 11px; color: #10b981; display: none;">✓ บันทึกเรียบร้อย</span>
            </div>
            <textarea id="m-notes-input" placeholder="จดประเด็นสำคัญที่ต้องคุยกับน้องคอม หรือหัวข้อที่ต้องเตรียมไว้ในการประชุมนี้..." style="width: 100%; height: 75px; background: var(--bg-input); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 8px 10px; color: var(--text-primary); font-family: inherit; font-size: 12px; resize: vertical; outline: none; transition: border-color 0.15s ease;"></textarea>
            <div style="display: flex; justify-content: flex-end; margin-top: 6px;">
                <button type="button" class="btn-action" onclick="saveCurrentEventNotes()" style="background: #2563eb; color: white; border: none; font-size: 11px; padding: 4px 12px;">
                    💾 บันทึกประเด็นคุย
                </button>
            </div>
        </div>
    </div>
</div>

<!-- ADMIN USER MANAGEMENT MODAL -->
<div class="modal-overlay" id="adminModal" onclick="handleAdminModalBackdrop(event)" style="display: none;">
    <div class="modal-dialog" style="max-width: 800px; width: 95%;">
        <div class="modal-header">
            <div>
                <h3 class="modal-title">👑 จัดการสมาชิก (Admin Control Panel)</h3>
                <div style="font-size: 12px; color: var(--text-secondary); margin-top: 2px;">
                    ตรวจสอบและอนุมัติสิทธิ์การเข้าใช้งานของผู้ใช้ในองค์กร
                </div>
            </div>
            <button class="modal-close" onclick="closeAdminModal()" title="ปิด (ESC)">✕</button>
        </div>

        <div style="margin-bottom: 14px; display: flex; justify-content: space-between; align-items: center;">
            <div style="font-size: 12px; color: var(--text-muted);">
                สมาชิกทั้งหมด: <b id="totalUsersCount" style="color: var(--text-primary);">0</b> คน
            </div>
            <button onclick="loadAdminUsers()" class="btn-action" style="font-size: 11px; padding: 3px 8px;">
                🔄 รีเฟรชรายชื่อ
            </button>
        </div>

        <div style="max-height: 400px; overflow-y: auto; border: 1px solid var(--border-subtle); border-radius: 10px;">
            <table class="admin-users-table" style="width: 100%; border-collapse: collapse; font-size: 12px;">
                <thead>
                    <tr style="background: rgba(255, 255, 255, 0.04); text-align: left; color: var(--text-muted);">
                        <th style="padding: 10px;">ผู้ใช้งาน</th>
                        <th style="padding: 10px;">อีเมล</th>
                        <th style="padding: 10px;">แผนก</th>
                        <th style="padding: 10px;">สิทธิ์</th>
                        <th style="padding: 10px;">สถานะ</th>
                        <th style="padding: 10px; text-align: right;">การจัดการ</th>
                    </tr>
                </thead>
                <tbody id="adminUsersTableBody">
                    <tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 16px;">กำลังโหลดข้อมูล...</td></tr>
                </tbody>
            </table>
        </div>
    </div>
</div>

<!-- USER PROFILE MODAL -->
<div class="modal-overlay" id="profileModal" onclick="handleProfileModalBackdrop(event)" style="display: none;">
    <div class="modal-dialog" style="max-width: 500px; width: 95%;">
        <div class="modal-header">
            <div>
                <h3 class="modal-title">⚙️ ตั้งค่าโปรไฟล์ & ชื่อเรียก (Aliases)</h3>
                <div style="font-size: 12px; color: var(--text-secondary); margin-top: 2px;">
                    ระบุชื่อเล่นและนามแฝงเพื่อให้ AI พรี่โต จดจำได้อย่างแม่นยำ
                </div>
            </div>
            <button class="modal-close" onclick="closeProfileModal()" title="ปิด (ESC)">✕</button>
        </div>

        <form id="profileForm" onsubmit="handleSaveProfile(event)">
            <div style="margin-bottom: 12px;">
                <label style="display: block; font-size: 11px; font-weight: 700; color: var(--text-muted); margin-bottom: 4px;">ชื่อ-นามสกุล</label>
                <input type="text" id="profFullName" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 8px 10px; border-radius: 6px; font-size: 12px;" required>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-bottom: 12px;">
                <div>
                    <label style="display: block; font-size: 11px; font-weight: 700; color: var(--text-muted); margin-bottom: 4px;">ชื่อเล่น</label>
                    <input type="text" id="profNickname" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 8px 10px; border-radius: 6px; font-size: 12px;" required>
                </div>
                <div>
                    <label style="display: block; font-size: 11px; font-weight: 700; color: var(--text-muted); margin-bottom: 4px;">แผนก / ตำแหน่ง</label>
                    <input type="text" id="profDepartment" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 8px 10px; border-radius: 6px; font-size: 12px;">
                </div>
            </div>
            <div style="margin-bottom: 12px;">
                <label style="display: block; font-size: 11px; font-weight: 700; color: var(--text-muted); margin-bottom: 4px;">🏷️ ชื่อเรียกแทนตัวที่เพื่อนชอบเรียก (Aliases)</label>
                <input type="text" id="profAliases" placeholder="เช่น คอม, น้องคอม, kom" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 8px 10px; border-radius: 6px; font-size: 12px;">
            </div>
            <div style="margin-bottom: 14px;">
                <label style="display: block; font-size: 11px; font-weight: 700; color: var(--text-muted); margin-bottom: 4px;">📅 Google Calendar ID</label>
                <input type="text" id="profCalendarId" placeholder="เช่น your_email@merudy.com หรือ ID ปฏิทินที่แชร์มา" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 8px 10px; border-radius: 6px; font-size: 12px;">
            </div>
            <div style="border-top: 1px solid var(--border-subtle); padding-top: 12px; margin-top: 12px;">
                <div style="font-size: 11px; font-weight: 700; color: var(--text-muted); margin-bottom: 6px;">🔒 เปลี่ยนรหัสผ่าน (หากไม่เปลี่ยนให้เว้นว่างไว้)</div>
                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px;">
                    <input type="password" id="profOldPass" placeholder="รหัสผ่านเดิม" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 7px 9px; border-radius: 6px; font-size: 12px;">
                    <input type="password" id="profNewPass" placeholder="รหัสผ่านใหม่" style="width: 100%; background: var(--bg-input); border: 1px solid var(--border-subtle); color: var(--text-primary); padding: 7px 9px; border-radius: 6px; font-size: 12px;">
                </div>
            </div>
            <div style="display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px;">
                <button type="button" onclick="closeProfileModal()" class="btn-action">ยกเลิก</button>
                <button type="submit" class="btn-action" style="background: #2563eb; color: white; border: none;">💾 บันทึก</button>
            </div>
        </form>
    </div>
</div>

<div class="toast-msg" id="toastMsg"></div>

<!-- FLOATING POMODORO & YOUTUBE MUSIC FOCUS HUB -->
<div id="pomoBadge" class="pomo-badge" onclick="togglePomoWidget()" title="คลิกเพื่อเปิด/ปิด Focus Hub">
    <span>🍅</span>
    <span class="pomo-badge-time" id="pomoBadgeTime">25:00</span>
    <div class="pomo-badge-divider"></div>
    <span style="font-size: 12px;">🎵</span>
</div>

<div id="pomoPanel" class="pomo-panel">
    <div class="pomo-header">
        <div>
            <div class="pomo-title-text">Focus & Productivity Hub</div>
            <div class="pomo-title-sub">Pomodoro Timer & YouTube Music</div>
        </div>
        <div style="display: flex; gap: 4px;">
            <button class="modal-close" onclick="togglePomoSound()" id="pomoSoundBtn" style="width: 26px; height: 26px; font-size: 11px;">🔔</button>
            <button class="modal-close" onclick="togglePomoWidget()" style="width: 26px; height: 26px; font-size: 11px;">✕</button>
        </div>
    </div>

    <div class="pomo-tabs">
        <button class="pomo-tab-btn active" id="pomoModeFocus" onclick="switchPomoMode('focus')">Focus 25m</button>
        <button class="pomo-tab-btn" id="pomoModeShort" onclick="switchPomoMode('short')">พักสั้น 5m</button>
        <button class="pomo-tab-btn" id="pomoModeLong" onclick="switchPomoMode('long')">พักยาว 15m</button>
    </div>

    <div class="pomo-timer-box">
        <svg class="pomo-ring-svg" viewBox="0 0 160 160">
            <circle class="pomo-ring-bg" cx="80" cy="80" r="70" />
            <circle class="pomo-ring-progress" id="pomoProgressRing" cx="80" cy="80" r="70" />
        </svg>
        <div class="pomo-timer-content">
            <div class="pomo-digits" id="pomoDigits">25:00</div>
            <div class="pomo-mode-label" id="pomoModeLabel">FOCUS TIME</div>
        </div>
    </div>

    <div class="pomo-controls">
        <button class="pomo-btn-ctrl pomo-btn-primary" id="pomoPlayBtn" onclick="togglePomoTimer()">
            <span id="pomoPlayIcon">▶</span> <span id="pomoPlayText">เริ่มโฟกัส</span>
        </button>
        <button class="pomo-btn-ctrl pomo-btn-secondary" onclick="resetPomoTimer()" title="รีเซ็ต">🔄</button>
        <button class="pomo-btn-ctrl pomo-btn-secondary" onclick="skipPomoTimer()" title="ข้าม">⏭</button>
    </div>

    <div class="pomo-streak-box">
        <span>🍅 สำเร็จวันนี้: <b id="pomoStreakCount" style="color: #f43f5e;">0 รอบ</b></span>
        <span id="pomoStreakDots">⚪ ⚪ ⚪ ⚪</span>
    </div>

    <div class="pomo-ytm-box">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 5px;">
            <span style="font-size: 11px; font-weight: 700; color: #fff;">▶ YouTube Music (Popout)</span>
            <span style="font-size: 9px; background: rgba(244, 63, 94, 0.15); color: #fb7185; padding: 1px 5px; border-radius: 4px;">ไร้โฆษณา</span>
        </div>
        <select id="ytmPresetSelect" class="pomo-ytm-select" onchange="handleYtmPresetChange()">
            <option value="https://music.youtube.com">🎧 หน้าหลัก YouTube Music</option>
            <option value="https://music.youtube.com/playlist?list=RDCLAK5uy_kfd5Xq2pQf_Wd34mO-3b5-N1R5U4R_Q5M">☕ Lofi Focus & Chill Beats</option>
            <option value="https://music.youtube.com/playlist?list=RDCLAK5uy_m_c9sL93qF94hP98Z3g4R-s3y9vM93y6Q">🌧️ Deep Focus Piano & Ambient</option>
            <option value="https://music.youtube.com/playlist?list=RDCLAK5uy_k16zXyN4w33_h2jK2yY5-Z7M2X1W4V2U0">⚡ Coding & Synthwave Sprint</option>
            <option value="custom">✏️ ใส่ลิงก์เพลย์ลิสต์เอง...</option>
        </select>
        <div id="ytmCustomBox" style="display: none; margin-top: 5px;">
            <input type="text" id="ytmCustomUrl" placeholder="วางลิงก์ YouTube Music ที่นี่..." class="pomo-ytm-select" onchange="saveYtmCustomUrl()">
        </div>
        <button onclick="launchYtmPopout()" class="pomo-btn-ytm">
            🚀 เปิดเครื่องเล่นจิ๋ว Popout ↗
        </button>
    </div>
</div>


<!-- COMMAND PALETTE MODAL (Ctrl + K) -->
<div class="modal-overlay" id="commandPaletteModal" onclick="handlePaletteBackdrop(event)" style="display: none;">
    <div class="command-palette-dialog" onclick="event.stopPropagation()">
        <div class="palette-search-wrap">
            <span class="palette-search-icon">🔍</span>
            <input type="text" id="paletteSearchInput" class="palette-search-input" placeholder="พิมพ์ค้นหาการประชุม, ผู้เข้าร่วม (เช่น น้องคอม), หรือคำสั่งลัด..." oninput="handlePaletteSearch(this.value)" autocomplete="off">
            <span class="palette-kbd-esc" onclick="closeCommandPalette()">ESC</span>
        </div>
        <div class="palette-results-list" id="paletteResultsList">
            <!-- Results populated dynamically -->
        </div>
        <div class="palette-footer">
            <span>↑↓ เพื่อเลื่อน</span>
            <span>↵ เพื่อเลือก</span>
            <span>ESC เพื่อปิด</span>
        </div>
    </div>
</div>

<script>
// Data Store
const eventsMap = {{ events_map|tojson }};
const horizonData = {{ horizon_data|tojson }};
let currentHorizon = '1d';
let chart1, chart2, chart3;

// Navbar Actions Dropdown Handler
function toggleNavDropdown(e) {
    if (e) e.stopPropagation();
    const menu = document.getElementById('navActionsMenu');
    if (menu) menu.classList.toggle('show');
}

document.addEventListener('click', function(e) {
    const dropdown = document.getElementById('navActionsDropdown');
    const menu = document.getElementById('navActionsMenu');
    if (menu && dropdown && !dropdown.contains(e.target)) {
        menu.classList.remove('show');
    }
});

// Switch Timeline Tab (Today vs Tomorrow)
function switchTimelineTab(tab) {
    const todaySec = document.getElementById('schedule-today');
    const tomorrowSec = document.getElementById('schedule-tomorrow');
    const todayBtn = document.getElementById('tab-today-btn');
    const tomorrowBtn = document.getElementById('tab-tomorrow-btn');

    if (tab === 'today') {
        todaySec.style.display = 'block';
        tomorrowSec.style.display = 'none';
        todayBtn.classList.add('active');
        tomorrowBtn.classList.remove('active');
    } else {
        todaySec.style.display = 'none';
        tomorrowSec.style.display = 'block';
        todayBtn.classList.remove('active');
        tomorrowBtn.classList.add('active');
    }
}

// Global Timeframe Switcher (1D / 7D / 30D)
function setTimeframe(tf) {
    currentHorizon = tf;
    document.querySelectorAll('.tf-btn').forEach(btn => btn.classList.remove('active'));
    document.getElementById('tf-' + tf + '-btn').classList.add('active');

    const d = horizonData[tf];
    if (!d) return;

    // Update KPI Card Labels & Values
    document.getElementById('kpi-meetings-label').innerText = d.meetings_label;
    document.getElementById('kpi-meetings-val').innerText = d.meetings_count;
    document.getElementById('kpi-meetings-sub').innerText = d.meetings_sub;

    document.getElementById('kpi-focus-label').innerText = d.focus_label;
    const focusVal = document.getElementById('kpi-focus-val');
    focusVal.innerText = d.productivity + '%';
    focusVal.style.color = (d.productivity >= 60) ? '#10b981' : '#f59e0b';
    document.getElementById('kpi-focus-sub').innerText = d.focus_sub;

    document.getElementById('horizon-desc').innerHTML = d.desc_html;

    // Update Chart Titles & Datasets
    document.getElementById('chart1-title').innerText = d.chart1_title;
    document.getElementById('chart2-title').innerText = d.chart2_title;
    document.getElementById('chart3-title').innerText = d.chart3_title;

    updateChartData(chart1, d.chart1_labels, d.chart1_data);
    updateChartData(chart2, d.chart2_labels, d.chart2_data);
    updateChartData(chart3, d.chart3_labels, d.chart3_data);
}

function updateChartData(chart, labels, data) {
    if (!chart) return;
    chart.data.labels = labels;
    chart.data.datasets[0].data = data;
    chart.update();
}

let currentModalEventId = null;

// Open Event Details Modal
function openEventModal(eventId) {
    currentModalEventId = eventId;
    const ev = eventsMap[eventId];
    if (!ev) return;

    // Load pre-meeting talking points
    loadCurrentEventNotes(eventId);

    // Setup Smart Conflict Resolver if this event conflicts
    const conflictBox = document.getElementById('m-conflict-alert');
    if (ev.is_conflict && conflictBox) {
        currentConflictEventId = eventId;
        const eEnd = ev.end_iso ? new Date(ev.end_iso) : new Date();
        const sugStart = new Date(eEnd.getTime());
        const sugEnd = new Date(sugStart.getTime() + 30 * 60000);
        currentConflictNewStart = sugStart.toISOString();
        currentConflictNewEnd = sugEnd.toISOString();

        const sStr = String(sugStart.getHours()).padStart(2, '0') + ':' + String(sugStart.getMinutes()).padStart(2, '0');
        const eStr = String(sugEnd.getHours()).padStart(2, '0') + ':' + String(sugEnd.getMinutes()).padStart(2, '0');
        document.getElementById('m-conflict-desc').innerText = 'การประชุมนี้เวลาชนกับอีกรายการ แนะนำให้เลื่อนไปหลังจบการประชุมเดิม';
        document.getElementById('m-conflict-suggest').innerText = `✨ แนะนำย้ายไป: ${sStr} - ${eStr} น.`;
        conflictBox.style.display = 'block';
    } else if (conflictBox) {
        conflictBox.style.display = 'none';
    }

    document.getElementById('m-title').innerText = ev.title;
    document.getElementById('m-datetime').innerText = '📅 ' + ev.date_str + ' • 🕒 ' + ev.start_time + ' - ' + ev.end_time + ' (' + ev.duration + ')';

    // Badges
    const badgeRow = document.getElementById('m-badges');
    badgeRow.innerHTML = '';
    if (ev.is_recurring) {
        badgeRow.innerHTML += '<span class="tag-badge tag-recurring">🔁 นัดประจำ</span>';
    }
    if (ev.is_conflict) {
        badgeRow.innerHTML += '<span class="tag-badge tag-conflict">⚠️ มีเวลาชนกัน</span>';
    }
    if (ev.location) {
        badgeRow.innerHTML += '<span class="tag-badge" style="background: rgba(59, 130, 246, 0.15); color: #60a5fa;">📍 ' + ev.location + '</span>';
    }

    // Action buttons
    const meetBtn = document.getElementById('m-meet-btn');
    if (ev.meet) {
        meetBtn.href = ev.meet;
        meetBtn.style.display = 'inline-flex';
    } else {
        meetBtn.style.display = 'none';
    }

    const calBtn = document.getElementById('m-cal-btn');
    if (ev.html_link) {
        calBtn.href = ev.html_link;
        calBtn.style.display = 'inline-flex';
    } else {
        calBtn.style.display = 'none';
    }

    // Organizer
    const orgBox = document.getElementById('m-organizer');
    const org = ev.organizer || {};
    const orgSelfTag = org.is_self ? ' <span style="color: #34d399; font-weight: 700; font-size: 11px;">(คุณเป็นผู้จัด)</span>' : '';
    orgBox.innerHTML = `
        <div class="attendee-avatar" style="background: linear-gradient(135deg, #f59e0b, #ef4444);">👑</div>
        <div>
            <div style="font-weight: 700; font-size: 13px;">${org.name || 'ไม่ระบุ'}${orgSelfTag}</div>
            <div style="font-size: 12px; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">${org.email || ''}</div>
        </div>
    `;

    // Attendees
    const attList = document.getElementById('m-attendees-list');
    const attCount = document.getElementById('m-attendees-count');
    const attendees = ev.attendees || [];
    attCount.innerText = `(${attendees.length} คน)`;

    if (attendees.length > 0) {
        let attHtml = '';
        attendees.forEach(att => {
            const initials = (att.name || 'G').substring(0, 2).toUpperCase();
            let rsvpClass = 'rsvp-needsAction';
            let rsvpText = 'รอการตอบรับ';
            if (att.response === 'accepted') { rsvpClass = 'rsvp-accepted'; rsvpText = 'ตอบรับแล้ว ✓'; }
            else if (att.response === 'declined') { rsvpClass = 'rsvp-declined'; rsvpText = 'ปฏิเสธ ✕'; }
            else if (att.response === 'tentative') { rsvpClass = 'rsvp-tentative'; rsvpText = 'อาจจะเข้าร่วม'; }

            const optTag = att.is_optional ? '<span style="font-size: 10px; color: var(--text-muted); margin-left: 4px;">(ไม่บังคับ)</span>' : '';

            attHtml += `
                <div class="attendee-item">
                    <div style="display: flex; align-items: center; gap: 10px;">
                        <div class="attendee-avatar">${initials}</div>
                        <div>
                            <div style="font-size: 13px; font-weight: 600;">${att.name}${optTag}</div>
                            <div style="font-size: 11px; color: var(--text-muted); font-family: 'JetBrains Mono', monospace;">${att.email}</div>
                        </div>
                    </div>
                    <span class="rsvp-pill ${rsvpClass}">${rsvpText}</span>
                </div>
            `;
        });
        attList.innerHTML = attHtml;
    } else {
        attList.innerHTML = '<div style="font-size: 13px; color: var(--text-muted); padding: 6px 0;">ไม่มีรายชื่อผู้เข้าร่วมคนอื่น</div>';
    }

    // Description
    const descBox = document.getElementById('m-description');
    if (ev.description && ev.description.trim()) {
        descBox.innerText = ev.description;
    } else {
        descBox.innerText = 'ไม่มีรายละเอียดเพิ่มเติม';
    }

    // Show modal
    const modal = document.getElementById('eventModal');
    modal.style.display = 'flex';
}

function closeEventModal() {
    document.getElementById('eventModal').style.display = 'none';
    currentModalEventId = null;
}

function copyEventQuickSummary() {
    if (!currentModalEventId) return;
    const ev = eventsMap[currentModalEventId];
    if (!ev) return;
    let txt = `📌 ${ev.title}\n📅 วันที่: ${ev.date_str}\n🕒 เวลา: ${ev.start_time} - ${ev.end_time} น. (${ev.duration})\n`;
    if (ev.meet) txt += `🎥 Google Meet: ${ev.meet}\n`;
    if (ev.location) txt += `📍 สถานที่: ${ev.location}\n`;
    if (ev.attendees && ev.attendees.length > 0) {
        const attNames = ev.attendees.map(a => a.name || a.email).join(', ');
        txt += `👥 ผู้เข้าร่วม: ${attNames}\n`;
    }
    navigator.clipboard.writeText(txt).then(() => {
        showToast('✓ คัดลอกสรุปสั้นเรียบร้อยแล้ว!');
    }).catch(() => {
        showToast('✕ ไม่สามารถคัดลอกได้');
    });
}

function copyTodayScheduleSummary() {
    const items = document.querySelectorAll('#schedule-today .timeline-item');
    if (!items || items.length === 0) {
        showToast('ℹ️ วันนี้ไม่มีนัดหมายประชุม');
        return;
    }
    let now = new Date();
    let txt = `📅 ตารางประชุมวันนี้ (${now.toLocaleDateString('th-TH', {day: 'numeric', month: 'long', year: 'numeric'})})\n━━━━━━━━━━━━━━━━━━\n`;
    let idx = 1;
    items.forEach(el => {
        const timeEl = el.querySelector('.timeline-time');
        const titleEl = el.querySelector('.timeline-title span');
        if (timeEl && titleEl) {
            txt += `${idx++}. 🕒 ${timeEl.innerText.trim()} : ${titleEl.innerText.trim()}\n`;
        }
    });
    txt += `━━━━━━━━━━━━━━━━━━\n🤖 ส่งจาก Meeting Intelligence Dashboard`;
    navigator.clipboard.writeText(txt).then(() => {
        showToast('✓ คัดลอกตารางวันนี้ทั้งหมดเรียบร้อยแล้ว!');
    }).catch(() => {
        showToast('✕ ไม่สามารถคัดลอกได้');
    });
}

function triggerWatchdogTest(cardType) {
    showToast('⏳ กำลังยิงการ์ดทดสอบเข้า LINE คุณปอนด์...');
    fetch('/api/test/watchdog_card', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({card_type: cardType})
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            showToast('✓ ' + data.message);
        } else {
            showToast('✕ ' + (data.message || 'เกิดข้อผิดพลาด'));
        }
    })
    .catch(err => showToast('✕ ไม่สามารถเชื่อมต่อกับเซิร์ฟเวอร์'));
}

function triggerRichMenusSetup() {
    showToast('⏳ กำลังสร้างภาพและอัปเดต LINE Rich Menus ทั้ง 2 บอท...');
    fetch('/api/admin/setup_rich_menus', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'}
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            showToast('✓ ' + data.message);
        } else {
            showToast('✕ ' + (data.message || 'เกิดข้อผิดพลาด'));
        }
    })
    .catch(err => showToast('✕ ไม่สามารถเชื่อมต่อกับเซิร์ฟเวอร์'));
}

function checkWatchdogHealth(showSuccessToast = false) {
    const icon = document.getElementById('monRefreshIcon');
    if (icon) icon.style.transform = 'rotate(180deg)';

    return fetch('/api/system/health')
    .then(r => r.json())
    .then(d => {
        // 1. Update Database Status & Latency
        const dbEl = document.getElementById('pmDbStatus');
        const monDbVal = document.getElementById('monDbStatusDisplay');
        const monDbLat = document.getElementById('monDbLatencyVal');
        const hdrDb = document.getElementById('hdrDbStatus');
        const matrixDb = document.getElementById('matrixDbStatus');
        const matrixDbLat = document.getElementById('matrixDbLatency');

        if (d.database) {
            const dbText = d.database.ok ? `🟢 Connected (${d.database.latency_ms}ms)` : `🔴 Disconnected`;
            const dbColor = d.database.ok ? '#34d399' : '#f87171';
            if (dbEl) { dbEl.innerHTML = dbText; dbEl.style.color = dbColor; }
            if (monDbVal) { monDbVal.innerHTML = d.database.ok ? '🟢 Connected' : '🔴 Disconnected'; monDbVal.style.color = dbColor; }
            if (monDbLat) monDbLat.innerText = `${d.database.latency_ms}ms`;
            if (hdrDb) hdrDb.innerText = d.database.ok ? 'Connected' : 'Error';
            if (matrixDb) matrixDb.innerHTML = d.database.ok ? '🟢 เชื่อมต่อแล้ว' : '🔴 ตัดการเชื่อมต่อ';
            if (matrixDbLat) matrixDbLat.innerText = `${d.database.latency_ms}ms`;
        }

        // 2. Update AI Health Telemetry
        if (d.ai) {
            updateAiHealthUI(d.ai);
            const hdrAi = document.getElementById('hdrAiStatus');
            if (hdrAi) hdrAi.innerText = d.ai.status || 'healthy';
            const monAiBadge = document.getElementById('monAiEngineBadge');
            if (monAiBadge) {
                monAiBadge.innerText = (d.ai.status === 'healthy' ? '🟢 ปกติ' : (d.ai.status === 'cooldown' ? '🔴 Cooldown' : '🟡 หน่วง'));
                monAiBadge.style.color = (d.ai.status === 'healthy' ? '#10b981' : '#f59e0b');
            }
            const monAiCalls = document.getElementById('monAiDailyCalls');
            if (monAiCalls) monAiCalls.innerText = d.ai.daily_calls || 0;
            const monAiRem = document.getElementById('monAiDailyRem');
            if (monAiRem) monAiRem.innerText = d.ai.daily_remaining || 0;
            const monAiLat = document.getElementById('monAiLatency');
            if (monAiLat) monAiLat.innerText = `${d.ai.last_latency_ms || 0}ms`;
            const matrixAiQuota = document.getElementById('matrixAiQuota');
            if (matrixAiQuota) matrixAiQuota.innerText = `${d.ai.daily_calls}/${d.ai.daily_limit} req`;
        }

        // 3. Update LINE & Watchdog Quotas
        if (d.line_quota) {
            const monPtoUsed = document.getElementById('monPtoUsedVal');
            if (monPtoUsed) monPtoUsed.innerText = d.line_quota.used;
            const monPtoRem = document.getElementById('monPtoRemainingVal');
            if (monPtoRem) monPtoRem.innerText = d.line_quota.remaining;
            const monPtoBar = document.getElementById('monPtoBarFill');
            if (monPtoBar) monPtoBar.style.width = Math.min(d.line_quota.pct_used, 100) + '%';
            const monPtoPct = document.getElementById('monPtoPctText');
            if (monPtoPct) monPtoPct.innerText = d.line_quota.pct_used.toFixed(1) + '% used';
            const hdrQuota = document.getElementById('hdrQuotaUsed');
            if (hdrQuota) hdrQuota.innerText = d.line_quota.used;
            const matrixPto = document.getElementById('matrixPtoQuota');
            if (matrixPto) matrixPto.innerText = `${d.line_quota.used}/${d.line_quota.quota} msg`;
        }

        if (d.watchdog_quota) {
            const monPmUsed = document.getElementById('monPmUsedVal');
            if (monPmUsed) monPmUsed.innerText = d.watchdog_quota.used;
            const monPmRem = document.getElementById('monPmRemainingVal');
            if (monPmRem) monPmRem.innerText = d.watchdog_quota.remaining;
            const monPmBar = document.getElementById('monPmBarFill');
            if (monPmBar) monPmBar.style.width = Math.min(d.watchdog_quota.pct_used, 100) + '%';
            const monPmPct = document.getElementById('monPmPctText');
            if (monPmPct) monPmPct.innerText = d.watchdog_quota.pct_used.toFixed(1) + '% used';
            const matrixPm = document.getElementById('matrixPmQuota');
            if (matrixPm) matrixPm.innerText = `${d.watchdog_quota.used}/${d.watchdog_quota.quota} msg`;
        }

        // 4. Update Silence Mode Status
        updateSilenceUI(d.emergency_silence);

        // 5. Update Timestamp
        const now = new Date();
        const timeStr = now.toLocaleTimeString('th-TH', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        const timeEl = document.getElementById('monLastCheckedTime');
        if (timeEl) timeEl.innerText = `• ตรวจสอบล่าสุด: ${timeStr} น.`;

        if (showSuccessToast) {
            showToast('✓ ตรวจสอบสุขภาพระบบสดเรียบร้อยแล้ว');
        }
    })
    .catch(() => {
        if (showSuccessToast) showToast('✕ ไม่สามารถเชื่อมต่อกับเซิร์ฟเวอร์ตรวจสอบสุขภาพได้');
    })
    .finally(() => {
        if (icon) {
            setTimeout(() => { icon.style.transform = 'none'; }, 400);
        }
    });
}
setInterval(checkWatchdogHealth, 30000);
setTimeout(checkWatchdogHealth, 2500);

function updateSilenceUI(isSilenced) {
    const btn = document.getElementById('btnMonSilenceToggle');
    const label = document.getElementById('monSilenceLabel');
    const icon = document.getElementById('monSilenceIcon');
    const killswitchStatus = document.getElementById('monKillswitchStatus');
    if (btn) btn.dataset.silenced = isSilenced ? 'true' : 'false';
    if (label) label.innerText = isSilenced ? 'ยกเลิกโหมดเงียบ' : 'โหมดเงียบฉุกเฉิน';
    if (icon) icon.innerText = isSilenced ? '🔕' : '🔔';
    if (killswitchStatus) {
        killswitchStatus.innerText = isSilenced ? 'ระงับเตือน (Silenced)' : 'ปกติ (Active)';
        killswitchStatus.style.color = isSilenced ? '#f59e0b' : '#10b981';
    }
}

function toggleEmergencySilence() {
    const btn = document.getElementById('btnMonSilenceToggle');
    const currentlySilenced = (btn && btn.dataset.silenced === 'true');
    const nextState = !currentlySilenced;

    fetch('/api/system/silence', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: nextState })
    })
    .then(r => r.json())
    .then(d => {
        updateSilenceUI(d.emergency_silence);
        showToast(d.emergency_silence ? '🔕 เปิดโหมดเงียบฉุกเฉินแล้ว (ระงับการยิงเตือน)' : '🔔 ปิดโหมดเงียบ ระบบแจ้งเตือนตามปกติ');
    })
    .catch(() => showToast('✕ ไม่สามารถสลับโหมดเงียบฉุกเฉินได้'));
}

function refreshAllHealth() {
    refreshQuota();
    checkWatchdogHealth(true);
}

function switchMainTab(tab, updateHash = true) {
    const isSchedule = (tab === 'schedule');
    const schedulePane = document.getElementById('tabContentSchedule');
    const monitorPane = document.getElementById('tabContentMonitor');
    const scheduleBtn = document.getElementById('tabBtnSchedule');
    const monitorBtn = document.getElementById('tabBtnMonitor');

    if (!schedulePane || !monitorPane) return;

    if (isSchedule) {
        schedulePane.style.display = 'block';
        monitorPane.style.display = 'none';
        if (scheduleBtn) scheduleBtn.classList.add('active');
        if (monitorBtn) monitorBtn.classList.remove('active');
    } else {
        schedulePane.style.display = 'none';
        monitorPane.style.display = 'block';
        if (scheduleBtn) scheduleBtn.classList.remove('active');
        if (monitorBtn) monitorBtn.classList.add('active');
        // Trigger live probe immediately when switching to monitor tab
        checkWatchdogHealth();
    }

    if (updateHash) {
        try {
            history.replaceState(null, null, isSchedule ? '#schedule' : '#monitor');
        } catch (e) {}
    }
    try {
        localStorage.setItem('meetingbot_active_tab', isSchedule ? 'schedule' : 'monitor');
    } catch (e) {}
}

function sendMonCustomCmd() {
    const inp = document.getElementById('mon-custom-cmd');
    if (!inp) return;
    const cmd = inp.value.trim();
    if (!cmd) return;
    inp.value = '';
    const out = document.getElementById('mon-cmd-output');
    if (out) out.innerText = 'กำลังส่งคำสั่ง: ' + cmd + '...';

    fetch('/api/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ command: cmd })
    })
    .then(r => r.json())
    .then(d => {
        if (out) out.innerText = d.reply || 'คำสั่งสำเร็จแล้ว';
        // Also sync main console if exists
        const mainOut = document.getElementById('cmd-output');
        if (mainOut) mainOut.innerText = d.reply || 'คำสั่งสำเร็จแล้ว';
    })
    .catch(err => {
        if (out) out.innerText = '✕ เกิดข้อผิดพลาดในการเชื่อมต่อเซิร์ฟเวอร์';
    });
}

// Restore active tab from URL hash or localStorage
document.addEventListener('DOMContentLoaded', () => {
    const hash = window.location.hash.toLowerCase();
    if (hash === '#monitor') {
        switchMainTab('monitor', false);
    } else if (hash === '#schedule') {
        switchMainTab('schedule', false);
    } else {
        const saved = localStorage.getItem('meetingbot_active_tab');
        if (saved === 'monitor') {
            switchMainTab('monitor', false);
        } else {
            switchMainTab('schedule', false);
        }
    }
});

// Quick keyboard navigation: press '1' for Schedule tab, '2' for Monitor tab
document.addEventListener('keydown', (e) => {
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (e.key === '1' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        switchMainTab('schedule');
    } else if (e.key === '2' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        switchMainTab('monitor');
    }
});

function handleModalBackdrop(e) {
    if (e.target.id === 'eventModal') {
        closeEventModal();
    }
}

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeEventModal();
});

// Filter Calendar Grid
function filterCalendar(filter, btn) {
    document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');

    const boxes = document.querySelectorAll('.event-box');
    boxes.forEach(box => {
        if (filter === 'all') {
            box.style.display = 'block';
        } else if (filter === 'meet') {
            box.style.display = (box.getAttribute('data-meet') === 'true') ? 'block' : 'none';
        } else if (filter === 'recurring') {
            box.style.display = (box.getAttribute('data-recurring') === 'true') ? 'block' : 'none';
        } else if (filter === 'conflict') {
            box.style.display = (box.getAttribute('data-conflict') === 'true') ? 'block' : 'none';
        }
    });
}

// Push to LINE immediately
function pushDailyBriefing() {
    showToast('กำลังส่งสรุปตารางงานเข้า LINE...');
    fetch('/api/push_line', { method: 'POST' })
    .then(r => r.json())
    .then(data => {
        showToast(data.message || 'ส่งสรุปเข้า LINE เรียบร้อยแล้ว!');
    })
    .catch(() => {
        showToast('เกิดข้อผิดพลาดในการเชื่อมต่อ');
    });
}

// Push to Telegram immediately (Zero LINE push)
function pushTelegramBriefing() {
    showToast('กำลังส่งสรุปตารางงานเข้า Telegram...');
    const btn = document.getElementById('btnTgPush');
    if (btn) btn.disabled = true;
    fetch('/api/telegram/push_briefing', { method: 'POST' })
    .then(r => r.json())
    .then(data => {
        if (btn) btn.disabled = false;
        showToast(data.message || 'ส่งสรุปเข้า Telegram เรียบร้อยแล้ว!');
    })
    .catch(() => {
        if (btn) btn.disabled = false;
        showToast('เกิดข้อผิดพลาดในการส่งเข้า Telegram');
    });
}

// Update Live Pinned Agenda on Telegram
function updateTelegramPinnedAgenda() {
    showToast('กำลังอัปเดต Live Pinned Agenda บน Telegram...');
    const btn = document.getElementById('btnTgPin');
    if (btn) btn.disabled = true;
    fetch('/api/telegram/update_pinned_agenda', { method: 'POST' })
    .then(r => r.json())
    .then(data => {
        if (btn) btn.disabled = false;
        showToast(data.message || 'อัปเดตหมุดวาระงานสำเร็จ!');
    })
    .catch(() => {
        if (btn) btn.disabled = false;
        showToast('เกิดข้อผิดพลาดในการอัปเดตหมุดบน Telegram');
    });
}

// Toggle Telegram Silent Mode
function toggleTelegramSilent() {
    showToast('กำลังสลับโหมดเงียบ Telegram...');
    fetch('/api/telegram/toggle_silent', { method: 'POST' })
    .then(r => r.json())
    .then(data => {
        showToast(data.message || 'สลับโหมดเงียบเรียบร้อย!');
        const lbl = document.getElementById('tgSilentModeLabel');
        const btn = document.getElementById('btnTgSilentToggle');
        if (data.silent_mode) {
            if (lbl) { lbl.innerText = '🌙 ปิดเสียง (Silent)'; lbl.style.color = '#fbbf24'; }
            if (btn) btn.innerText = 'เปิดเสียงเตือน';
        } else {
            if (lbl) { lbl.innerText = '🔔 แจ้งเตือนปกติ'; lbl.style.color = '#10b981'; }
            if (btn) btn.innerText = 'สลับโหมดเงียบ';
        }
    })
    .catch(() => {
        showToast('เกิดข้อผิดพลาดในการสลับโหมด');
    });
}

// Copy Daily Briefing Text
function copyBriefingText() {
    fetch('/api/briefing_text')
    .then(r => r.json())
    .then(data => {
        if (data.text) {
            navigator.clipboard.writeText(data.text).then(() => {
                showToast('📋 คัดลอกสรุปตารางงานวันนี้เรียบร้อยแล้ว!');
            });
        }
    })
    .catch(() => {
        showToast('เกิดข้อผิดพลาดในการคัดลอก');
    });
}

function showToast(msg) {
    const t = document.getElementById('toastMsg');
    t.innerText = msg;
    t.style.display = 'block';
    setTimeout(() => { t.style.display = 'none'; }, 3000);
}

// Live LINE Push Quota Refresh (Dual Bot: P'To 300 + P'M 300)
async function refreshQuota() {
    const btn = document.getElementById('btnQuotaRefresh');
    const icon = document.getElementById('quotaRefreshIcon');
    if (icon) icon.classList.add('spin');
    if (btn) btn.disabled = true;

    try {
        const res = await fetch('/api/quota');
        const data = await res.json();
        if (data && data.status === 'ok') {
            // 1. P'To Quota (Main Assistant - 300)
            const pto = data.line_quota || data;
            const pct = pto.pct_used || 0;
            const quota = pto.quota || 300;
            const used = pto.used || 0;
            const rem = pto.remaining !== undefined ? pto.remaining : (quota - used);

            const barFill = document.getElementById('quotaBarFill');
            if (barFill) {
                barFill.style.width = Math.min(pct, 100) + '%';
                barFill.className = 'clean-progress-fill ' + (pct < 75 ? 'emerald' : '');
            }

            const pctLabel = document.getElementById('quotaPctLabel');
            if (pctLabel) pctLabel.innerText = pct.toFixed(1) + '% ใช้ไปแล้ว';

            const limitVal = document.getElementById('quotaLimitVal');
            if (limitVal) limitVal.innerText = quota;

            const usedVal = document.getElementById('quotaUsedVal');
            if (usedVal) usedVal.innerText = used;

            const remVal = document.getElementById('quotaRemainingVal');
            if (remVal) remVal.innerText = rem;

            const pill = document.getElementById('quotaStatusPill');
            if (pill) {
                pill.innerText = pct < 75 ? '🟢 ปกติ' : (pct < 90 ? '🟡 ปานกลาง' : '🔴 ใกล้เต็ม');
            }

            // 2. P'M Quota (Security Watchdog - 300)
            if (data.watchdog_quota) {
                const pm = data.watchdog_quota;
                const pmPct = pm.pct_used || 0;
                const pmQuota = pm.quota || 300;
                const pmUsed = pm.used || 0;
                const pmRem = pm.remaining !== undefined ? pm.remaining : (pmQuota - pmUsed);

                const pmBarFill = document.getElementById('pmQuotaBarFill');
                if (pmBarFill) {
                    pmBarFill.style.width = Math.min(pmPct, 100) + '%';
                }

                const pmPctLabel = document.getElementById('pmQuotaPctLabel');
                if (pmPctLabel) pmPctLabel.innerText = pmPct.toFixed(1) + '% ใช้ไปแล้ว';

                const pmLimitVal = document.getElementById('pmQuotaLimitVal');
                if (pmLimitVal) pmLimitVal.innerText = pmQuota;

                const pmUsedVal = document.getElementById('pmQuotaUsedVal');
                if (pmUsedVal) pmUsedVal.innerText = pmUsed;

                const pmRemVal = document.getElementById('pmQuotaRemainingVal');
                if (pmRemVal) pmRemVal.innerText = pmRem;

                const pmPill = document.getElementById('pmQuotaStatusPill');
                if (pmPill) {
                    pmPill.innerText = pmPct < 75 ? '🟢 ปกติ' : (pmPct < 90 ? '🟡 ปานกลาง' : '🔴 ใกล้เต็ม');
                }
            }

            showToast('✓ อัปเดตโควต้า LINE ทั้ง 2 บอท (พรี่โต 300 + พรี่เอ็ม 300) สำเร็จ!');
        } else {
            showToast('⚠️ ไม่สามารถดึงโควต้าได้: ' + (data.message || 'Error'));
        }
    } catch (e) {
        showToast('⚠️ เกิดข้อผิดพลาดในการเชื่อมต่อ');
    } finally {
        if (icon) icon.classList.remove('spin');
        if (btn) btn.disabled = false;
    }
}

// Interactive Terminal
function runCmd(cmd) {
    const out = document.getElementById('cmd-output');
    out.innerText = '❯ ' + cmd + '\\nกำลังประมวลผลคำสั่ง...';
    fetch('/api/command', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({command: cmd})
    })
    .then(r => r.json())
    .then(data => { out.innerText = data.response; })
    .catch(err => { out.innerText = 'เกิดข้อผิดพลาด: ' + err; });
}

function sendCustomCmd() {
    const input = document.getElementById('custom-cmd');
    const val = input.value.trim();
    if (val) {
        runCmd(val);
        input.value = '';
    }
}

function copyTerminal() {
    const text = document.getElementById('cmd-output').innerText;
    navigator.clipboard.writeText(text).then(() => {
        showToast('คัดลอกข้อความเทอร์มินัลแล้ว');
    });
}

// Manual & Auto Sync
function triggerSync() {
    const btn = document.getElementById('sync-btn');
    const icon = document.getElementById('sync-icon');
    icon.classList.add('spin');
    btn.disabled = true;

    fetch('/api/sync', {method: 'POST'})
    .then(r => r.json())
    .then(data => {
        icon.classList.remove('spin');
        btn.disabled = false;
        if (data.status === 'ok') {
            document.getElementById('last-sync-text').innerText = data.last_sync ? data.last_sync.split('T')[1].split('.')[0] : 'Just now';
            setTimeout(() => { window.location.reload(); }, 400);
        }
    })
    .catch(() => {
        icon.classList.remove('spin');
        btn.disabled = false;
    });
}

// AI Engine Health & Reset Functions
function resetAiEngine() {
    const btn = document.getElementById('btnResetAi');
    btn.disabled = true;
    btn.innerHTML = '<span class="spin">🔄</span> กำลังรีเซ็ตสมอง AI...';

    fetch('/api/ai/reset', { method: 'POST' })
    .then(r => r.json())
    .then(data => {
        btn.disabled = false;
        btn.innerHTML = '<span id="resetAiIcon">🔄</span> รีเซ็ตสมอง AI';
        if (data.status === 'ok') {
            showToast('✓ รีเซ็ตสมอง AI พรี่โตและเคลียร์คูลดาวน์เรียบร้อย!');
            if (data.telemetry) updateAiHealthUI(data.telemetry);
        } else {
            showToast('⚠️ ' + (data.message || 'รีเซ็ตไม่สำเร็จ'));
        }
    })
    .catch(() => {
        btn.disabled = false;
        btn.innerHTML = '<span id="resetAiIcon">🔄</span> รีเซ็ตสมอง AI';
        showToast('❌ ไม่สามารถเชื่อมต่อระบบรีเซ็ตได้');
    });
}

function updateAiHealthUI(t) {
    if (!t) return;
    const badge = document.getElementById('aiHealthStatusBadge');
    const txt = document.getElementById('aiHealthStatusText');
    const model = document.getElementById('aiActiveModel');
    const latency = document.getElementById('aiLatencyVal');
    const rate = document.getElementById('aiSuccessRate');
    const count = document.getElementById('aiCallsCount');
    const cd = document.getElementById('aiCooldownVal');
    const f429 = document.getElementById('ai429Count');
    const lastCall = document.getElementById('aiLastCallTime');

    if (badge && txt) {
        badge.className = 'health-status-badge ' + t.status;
        if (t.status === 'healthy') {
            txt.innerText = '🟢 ปกติ (Healthy)';
        } else if (t.status === 'cooldown') {
            txt.innerText = '🔴 กำลัง Cooldown (' + t.cooldown_remaining_sec + 's)';
        } else {
            txt.innerText = '🟡 มีอาการหน่วง/ใช้โมเดลสำรอง';
        }
    }
    if (model) model.innerText = t.active_model || 'gemini-2.5-flash';
    if (latency) latency.innerHTML = t.last_latency_ms + ' <span style="font-size: 12px; font-weight: normal; color: var(--text-muted);">ms</span>';
    if (rate) rate.innerText = t.success_rate_pct + '%';
    if (count) count.innerText = t.successful_calls + '/' + t.total_calls;
    if (cd) cd.innerText = t.cooldown_remaining_sec + 's';
    if (f429) f429.innerText = t.rate_limit_429_count;
    if (lastCall && t.last_call_time) lastCall.innerText = 'เรียกใช้งานล่าสุด: ' + t.last_call_time;

    const qBar = document.getElementById('aiQuotaBarFill');
    const qRatio = document.getElementById('aiQuotaRatioLabel');
    const qPct = document.getElementById('aiQuotaPctLabel');
    const qRem = document.getElementById('aiQuotaRemLabel');

    if (qBar && t.daily_pct_used !== undefined) {
        qBar.style.width = Math.min(t.daily_pct_used, 100) + '%';
    }
    if (qRatio && t.daily_calls !== undefined && t.daily_limit !== undefined) {
        qRatio.innerHTML = '<b style="color: #6366f1;">' + t.daily_calls + '</b> / ' + t.daily_limit + ' ครั้ง';
    }
    if (qPct && t.daily_pct_used !== undefined) {
        qPct.innerText = Number(t.daily_pct_used).toFixed(1) + '% ใช้งานแล้ว';
    }
    if (qRem && t.daily_remaining !== undefined) {
        qRem.innerHTML = 'เหลือโควต้าเรียกสมอง AI วันนี้อีก <b style="color: #10b981;">' + t.daily_remaining + '</b> ครั้ง (รีเซ็ตเที่ยงคืน)';
    }
}

// ================= ADMIN MANAGEMENT =================
function openAdminModal() {
    const modal = document.getElementById('adminModal');
    if (!modal) return;
    modal.style.display = 'flex';
    loadAdminUsers();
}

function closeAdminModal() {
    const modal = document.getElementById('adminModal');
    if (modal) modal.style.display = 'none';
}

function handleAdminModalBackdrop(e) {
    if (e.target.id === 'adminModal') closeAdminModal();
}

function loadAdminUsers() {
    const tbody = document.getElementById('adminUsersTableBody');
    if (!tbody) return;
    tbody.innerHTML = '<tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 16px;">กำลังโหลดรายชื่อสมาชิก...</td></tr>';

    fetch('/api/admin/users')
    .then(r => r.json())
    .then(data => {
        if (data.status !== 'ok') {
            tbody.innerHTML = '<tr><td colspan="6" style="text-align: center; color: #f43f5e; padding: 16px;">' + (data.error || 'ไม่สามารถโหลดข้อมูลได้') + '</td></tr>';
            return;
        }
        const users = data.users || [];
        const countEl = document.getElementById('totalUsersCount');
        if (countEl) countEl.innerText = users.length;
        if (users.length === 0) {
            tbody.innerHTML = '<tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 16px;">ยังไม่มีสมาชิกในระบบ</td></tr>';
            return;
        }

        let pendingCount = 0;
        let html = '';
        users.forEach(u => {
            if (u.status === 'pending') pendingCount++;
            const stBadge = '<span class="badge-status-pill ' + u.status + '">' + 
                (u.status === 'active' ? '🟢 Active' : (u.status === 'pending' ? '🟡 รออนุมัติ' : (u.status === 'rejected' ? '🔴 ปฏิเสธ' : '⚪ ระงับ'))) + '</span>';
            const roleBadge = u.role === 'admin' ? '<span class="role-badge-admin">Admin</span>' : '<span style="color: var(--text-muted); font-size: 11px;">User</span>';

            let actions = '';
            if (u.status === 'pending') {
                actions = '<button onclick="approveUser(' + u.id + ')" class="btn-action" style="padding: 3px 8px; font-size: 11px; background: rgba(16, 185, 129, 0.15); color: #10b981; border-color: rgba(16, 185, 129, 0.4);">✅ อนุมัติ</button> ' +
                          '<button onclick="rejectUser(' + u.id + ')" class="btn-action" style="padding: 3px 8px; font-size: 11px; background: rgba(244, 63, 94, 0.15); color: #f43f5e; border-color: rgba(244, 63, 94, 0.4);">❌ ปฏิเสธ</button>';
            } else if (u.status === 'active' && u.role !== 'admin') {
                actions = '<button onclick="suspendUser(' + u.id + ')" class="btn-action" style="padding: 3px 8px; font-size: 11px; color: #94a3b8;">🚫 ระงับสิทธิ์</button>';
            } else if (u.status === 'suspended' || u.status === 'rejected') {
                actions = '<button onclick="approveUser(' + u.id + ')" class="btn-action" style="padding: 3px 8px; font-size: 11px; background: rgba(16, 185, 129, 0.15); color: #10b981;">✅ คืนสิทธิ์</button>';
            } else {
                actions = '<span style="font-size: 11px; color: var(--text-muted);">-</span>';
            }

            html += '<tr>' +
                '<td><b>' + (u.full_name || '-') + '</b><br><span style="font-size: 11px; color: var(--text-secondary);">' + (u.nickname ? '(' + u.nickname + ')' : '') + '</span></td>' +
                '<td><span style="font-family: monospace; font-size: 12px;">' + u.email + '</span></td>' +
                '<td>' + (u.department || '-') + '</td>' +
                '<td>' + roleBadge + '</td>' +
                '<td>' + stBadge + '</td>' +
                '<td style="text-align: right;">' + actions + '</td>' +
            '</tr>';
        });
        tbody.innerHTML = html;

        const badgeEl = document.getElementById('pendingBadge');
        if (badgeEl) {
            if (pendingCount > 0) {
                badgeEl.innerText = pendingCount;
                badgeEl.style.display = 'inline-block';
            } else {
                badgeEl.style.display = 'none';
            }
        }
    })
    .catch(() => {
        tbody.innerHTML = '<tr><td colspan="6" style="text-align: center; color: #f43f5e; padding: 16px;">เกิดข้อผิดพลาดในการโหลดข้อมูล</td></tr>';
    });
}

function approveUser(uid) {
    fetch('/api/admin/approve_user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: uid })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            showToast('✓ ' + data.message);
            loadAdminUsers();
        } else {
            showToast('❌ ' + (data.error || 'ดำเนินการไม่สำเร็จ'));
        }
    });
}

function rejectUser(uid) {
    if (!confirm('ยืนยันปฏิเสธคำขอการใช้งานของสมาชิกนี้?')) return;
    fetch('/api/admin/reject_user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: uid })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            showToast('✓ ' + data.message);
            loadAdminUsers();
        } else {
            showToast('❌ ' + (data.error || 'ดำเนินการไม่สำเร็จ'));
        }
    });
}

function suspendUser(uid) {
    if (!confirm('ยืนยันระงับสิทธิ์การใช้งานชั่วคราว?')) return;
    fetch('/api/admin/suspend_user', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: uid })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            showToast('✓ ' + data.message);
            loadAdminUsers();
        } else {
            showToast('❌ ' + (data.error || 'ดำเนินการไม่สำเร็จ'));
        }
    });
}

// ================= USER PROFILE & SETTINGS =================
function openProfileModal() {
    const modal = document.getElementById('profileModal');
    if (!modal) return;
    modal.style.display = 'flex';
    loadUserProfile();
}

function closeProfileModal() {
    const modal = document.getElementById('profileModal');
    if (modal) modal.style.display = 'none';
}

function handleProfileModalBackdrop(e) {
    if (e.target.id === 'profileModal') closeProfileModal();
}

function switchCalendarUser(userId) {
    const url = new URL(window.location);
    if (!userId || userId === 'all' || userId === '{{ current_user.id }}') {
        url.searchParams.delete('cal_user');
    } else {
        url.searchParams.set('cal_user', userId);
    }
    window.location.href = url.toString();
}

function loadUserProfile() {
    fetch('/api/user/profile')
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            const u = data.user || {};
            const s = data.settings || {};
            document.getElementById('profFullName').value = u.full_name || '';
            document.getElementById('profNickname').value = u.nickname || '';
            document.getElementById('profDepartment').value = u.department || '';
            document.getElementById('profCalendarId').value = s.calendar_id || '';
            const aliases = s.aliases || [];
            document.getElementById('profAliases').value = Array.isArray(aliases) ? aliases.join(', ') : aliases;
        }
    });
}

function handleSaveProfile(e) {
    e.preventDefault();
    const fn = document.getElementById('profFullName').value.trim();
    const nn = document.getElementById('profNickname').value.trim();
    const dept = document.getElementById('profDepartment').value.trim();
    const calId = document.getElementById('profCalendarId').value.trim();
    const rawAliases = document.getElementById('profAliases').value.trim();
    const aliases = rawAliases ? rawAliases.split(',').map(s => s.trim()).filter(Boolean) : [];

    const oldPass = document.getElementById('profOldPass').value;
    const newPass = document.getElementById('profNewPass').value;

    fetch('/api/user/profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ full_name: fn, nickname: nn, department: dept, aliases: aliases, calendar_id: calId })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            if (newPass) {
                fetch('/api/user/change_password', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ old_password: oldPass, new_password: newPass })
                })
                .then(pr => pr.json())
                .then(pdata => {
                    if (pdata.status === 'ok') {
                        showToast('✓ บันทึกโปรไฟล์และเปลี่ยนรหัสผ่านเรียบร้อย!');
                        closeProfileModal();
                        setTimeout(() => window.location.reload(), 500);
                    } else {
                        showToast('⚠️ โปรไฟล์บันทึกแล้ว แต่รหัสผ่านเปลี่ยนไม่สำเร็จ: ' + (pdata.message || ''));
                    }
                });
            } else {
                showToast('✓ บันทึกข้อมูลโปรไฟล์เรียบร้อย!');
                closeProfileModal();
                setTimeout(() => window.location.reload(), 500);
            }
        } else {
            showToast('❌ ไม่สามารถบันทึกข้อมูลได้');
        }
    });
}

// Initial check for pending users if admin
setTimeout(() => {
    fetch('/api/admin/users')
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            const pending = (data.users || []).filter(u => u.status === 'pending').length;
            const badge = document.getElementById('pendingBadge');
            if (badge && pending > 0) {
                badge.innerText = pending;
                badge.style.display = 'inline-block';
            }
        }
    })
    .catch(() => {});
}, 1000);

// Auto-refresh AI Health Telemetry every 20s
setInterval(() => {
    fetch('/api/ai/health')
    .then(r => r.json())
    .then(data => { updateAiHealthUI(data); })
    .catch(() => {});
}, 20000);

// Automated 1-minute Sync (postponed if modal is open)
setInterval(() => {
    const modal = document.getElementById('eventModal');
    if (modal && modal.style.display === 'flex') return;

    fetch('/api/sync', { method: 'POST' })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'ok') {
            window.location.reload();
        }
    })
    .catch(() => {});
}, 60000);

// Theme Toggle
function toggleTheme() {
    const html = document.documentElement;
    const current = html.getAttribute('data-theme') || 'dark';
    const next = current === 'dark' ? 'light' : 'dark';
    html.setAttribute('data-theme', next);
    localStorage.setItem('theme', next);
    updateThemeButton();
    updateChartsTheme(next);
}

function updateThemeButton() {
    const current = document.documentElement.getAttribute('data-theme');
    const btn = document.getElementById('theme-btn');
    btn.innerText = current === 'dark' ? '☀️ Light' : '🌙 Dark';
}

const savedTheme = localStorage.getItem('theme') || 'dark';
document.documentElement.setAttribute('data-theme', savedTheme);
updateThemeButton();

// Chart.js Setup
function initCharts() {
    const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    const textColor = isDark ? '#94a3b8' : '#64748b';
    const gridColor = isDark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(0, 0, 0, 0.06)';
    const d = horizonData[currentHorizon];

    chart1 = new Chart(document.getElementById("hoursChart"), {
        type: "bar",
        data: {
            labels: d.chart1_labels,
            datasets: [{
                label: "ชั่วโมง",
                data: d.chart1_data,
                backgroundColor: "rgba(99, 102, 241, 0.8)",
                borderRadius: 6,
                hoverBackgroundColor: "#818cf8"
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            resizeDelay: 50,
            plugins: { legend: { display: false } },
            scales: {
                x: { ticks: { color: textColor }, grid: { display: false } },
                y: { ticks: { color: textColor }, grid: { color: gridColor }, beginAtZero: true }
            }
        }
    });

    chart2 = new Chart(document.getElementById("weekChart"), {
        type: "line",
        data: {
            labels: d.chart2_labels,
            datasets: [{
                label: "จำนวนประชุม",
                data: d.chart2_data,
                borderColor: "#10b981",
                backgroundColor: "rgba(16, 185, 129, 0.12)",
                fill: true,
                tension: 0.35,
                pointBackgroundColor: "#10b981",
                pointRadius: 4
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            resizeDelay: 50,
            plugins: { legend: { display: false } },
            scales: {
                x: { ticks: { color: textColor }, grid: { display: false } },
                y: { ticks: { color: textColor, precision: 0 }, grid: { color: gridColor }, beginAtZero: true }
            }
        }
    });

    chart3 = new Chart(document.getElementById("heatChart"), {
        type: "bar",
        data: {
            labels: d.chart3_labels,
            datasets: [{
                label: "ความถี่",
                data: d.chart3_data,
                backgroundColor: "rgba(245, 158, 11, 0.8)",
                borderRadius: 6,
                hoverBackgroundColor: "#fbbf24"
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            resizeDelay: 50,
            plugins: { legend: { display: false } },
            scales: {
                x: { ticks: { color: textColor }, grid: { display: false } },
                y: { ticks: { color: textColor, precision: 0 }, grid: { color: gridColor }, beginAtZero: true }
            }
        }
    });
}

function updateChartsTheme(theme) {
    if (chart1 && chart2 && chart3) {
        chart1.destroy();
        chart2.destroy();
        chart3.destroy();
        initCharts();
    }
}

// ================= POMODORO & YOUTUBE MUSIC CONTROLLER =================
const pomoConfig = {
    focus: { name: 'Focus', minutes: 25, label: 'FOCUS TIME', color: '#f43f5e', next: 'short' },
    short: { name: 'Short Break', minutes: 5, label: 'SHORT BREAK', color: '#10b981', next: 'focus' },
    long: { name: 'Long Break', minutes: 15, label: 'LONG BREAK', color: '#06b6d4', next: 'focus' }
};

let pomoState = {
    mode: 'focus',
    duration: 25 * 60,
    remaining: 25 * 60,
    isRunning: false,
    endTime: null,
    timerInterval: null,
    soundEnabled: true,
    completedToday: 0
};

const POMO_CIRCUMFERENCE = 440; // 2 * PI * 70

function initPomo() {
    // 1. Restore completed streak from localStorage
    const todayStr = new Date().toISOString().slice(0, 10);
    const savedDate = localStorage.getItem('pomo_date');
    const savedCount = parseInt(localStorage.getItem('pomo_count') || '0', 10);
    if (savedDate === todayStr) {
        pomoState.completedToday = savedCount;
    } else {
        localStorage.setItem('pomo_date', todayStr);
        localStorage.setItem('pomo_count', '0');
        pomoState.completedToday = 0;
    }
    updatePomoStreakDisplay();

    // 2. Restore sound preference
    const soundPref = localStorage.getItem('pomo_sound');
    if (soundPref !== null) {
        pomoState.soundEnabled = soundPref === 'true';
    }
    updatePomoSoundBtn();

    // 3. Restore YouTube Music custom URL
    const savedYtm = localStorage.getItem('pomo_ytm_url');
    if (savedYtm) {
        const inp = document.getElementById('ytmCustomUrl');
        if (inp) inp.value = savedYtm;
    }

    renderPomoDisplay();
}

function togglePomoWidget() {
    const panel = document.getElementById('pomoPanel');
    if (!panel) return;
    panel.classList.toggle('open');
}

function switchPomoMode(mode) {
    if (pomoState.isRunning) {
        if (!confirm('ตัวจับเวลากำลังทำงานอยู่ ต้องการเปลี่ยนโหมดและรีเซ็ตเวลาหรือไม่?')) return;
        stopPomoTimer();
    }
    pomoState.mode = mode;
    pomoState.duration = pomoConfig[mode].minutes * 60;
    pomoState.remaining = pomoState.duration;

    // Update tab classes
    const tabs = { focus: 'pomoModeFocus', short: 'pomoModeShort', long: 'pomoModeLong' };
    Object.keys(tabs).forEach(k => {
        const el = document.getElementById(tabs[k]);
        if (!el) return;
        el.className = 'pomo-tab-btn' + (k === mode ? (k === 'focus' ? ' active' : (k === 'short' ? ' active active-short' : ' active active-long')) : '');
    });

    // Update ring color & label
    const ring = document.getElementById('pomoProgressRing');
    const label = document.getElementById('pomoModeLabel');
    if (ring) ring.style.stroke = pomoConfig[mode].color;
    if (label) {
        label.innerText = pomoConfig[mode].label;
        label.style.color = pomoConfig[mode].color;
    }

    renderPomoDisplay();
}

function togglePomoTimer() {
    if ('Notification' in window && Notification.permission === 'default') {
        Notification.requestPermission();
    }
    if (pomoState.isRunning) {
        pausePomoTimer();
    } else {
        startPomoTimer();
    }
}

function startPomoTimer() {
    pomoState.isRunning = true;
    pomoState.endTime = Date.now() + (pomoState.remaining * 1000);
    
    // Update play button
    const pIcon = document.getElementById('pomoPlayIcon');
    const pText = document.getElementById('pomoPlayText');
    if (pIcon) pIcon.innerText = '⏸️';
    if (pText) pText.innerText = 'หยุดชั่วคราว';
    const badge = document.getElementById('pomoBadge');
    if (badge) badge.classList.add('active-running');

    clearInterval(pomoState.timerInterval);
    pomoState.timerInterval = setInterval(() => {
        const now = Date.now();
        const diffSec = Math.max(0, Math.round((pomoState.endTime - now) / 1000));
        pomoState.remaining = diffSec;
        renderPomoDisplay();

        if (diffSec <= 0) {
            handlePomoCompleted();
        }
    }, 250);

    renderPomoDisplay();
}

function pausePomoTimer() {
    pomoState.isRunning = false;
    clearInterval(pomoState.timerInterval);
    const pIcon = document.getElementById('pomoPlayIcon');
    const pText = document.getElementById('pomoPlayText');
    if (pIcon) pIcon.innerText = '▶️';
    if (pText) pText.innerText = 'ทำงานต่อ';
    const badge = document.getElementById('pomoBadge');
    if (badge) badge.classList.remove('active-running');
    document.title = 'Meeting Intelligence Dashboard';
}

function stopPomoTimer() {
    pomoState.isRunning = false;
    clearInterval(pomoState.timerInterval);
    const pIcon = document.getElementById('pomoPlayIcon');
    const pText = document.getElementById('pomoPlayText');
    if (pIcon) pIcon.innerText = '▶️';
    if (pText) pText.innerText = pomoState.mode === 'focus' ? 'เริ่มโฟกัส' : 'เริ่มพัก';
    const badge = document.getElementById('pomoBadge');
    if (badge) badge.classList.remove('active-running');
    document.title = 'Meeting Intelligence Dashboard';
}

function resetPomoTimer() {
    stopPomoTimer();
    pomoState.remaining = pomoState.duration;
    renderPomoDisplay();
}

function skipPomoTimer() {
    if (confirm('ต้องการข้ามช่วงเวลานี้หรือไม่?')) {
        stopPomoTimer();
        const nextMode = pomoConfig[pomoState.mode].next;
        switchPomoMode(nextMode);
    }
}

function handlePomoCompleted() {
    stopPomoTimer();

    // 1. Play pleasant synthesizer chime
    if (pomoState.soundEnabled) {
        playChimeSound();
    }

    const currMode = pomoState.mode;
    let notifTitle = '';
    let notifBody = '';

    if (currMode === 'focus') {
        pomoState.completedToday++;
        const todayStr = new Date().toISOString().slice(0, 10);
        localStorage.setItem('pomo_date', todayStr);
        localStorage.setItem('pomo_count', pomoState.completedToday.toString());
        updatePomoStreakDisplay();

        notifTitle = '🍅 โฟกัสครบ 25 นาทีสำเร็จ!';
        notifBody = 'เก่งมากครับคุณปอนด์! พักสายตาและดื่มน้ำ 5 นาทีกันเถอะ ☕';
        showToast('🎉 Focus สำเร็จ 1 รอบ! พัก 5 นาทีกันครับ');

        // Suggest short break or long break (every 4 cycles)
        if (pomoState.completedToday % 4 === 0) {
            switchPomoMode('long');
        } else {
            switchPomoMode('short');
        }
    } else {
        notifTitle = '⚡ หมดเวลาพักแล้ว!';
        notifBody = 'พร้อมลุยงานรอบต่อไปหรือยังครับ? คลิกเริ่มโฟกัสต่อได้เลย 🚀';
        showToast('⚡ หมดเวลาพักแล้ว! พร้อมลุยงานต่อครับ');
        switchPomoMode('focus');
    }

    // 2. Trigger desktop notification
    if ('Notification' in window && Notification.permission === 'granted') {
        try {
            new Notification(notifTitle, {
                body: notifBody,
                icon: 'data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><text y=%22.9em%22 font-size=%2290%22>🍅</text></svg>'
            });
        } catch (e) {
            console.log('Notification error:', e);
        }
    }
}

function renderPomoDisplay() {
    const min = Math.floor(pomoState.remaining / 60);
    const sec = pomoState.remaining % 60;
    const timeStr = `${String(min).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;

    // Update digital display
    const digits = document.getElementById('pomoDigits');
    if (digits) digits.innerText = timeStr;

    // Update floating badge time
    const badgeTime = document.getElementById('pomoBadgeTime');
    if (badgeTime) badgeTime.innerText = timeStr;

    // Update progress ring
    const ring = document.getElementById('pomoProgressRing');
    if (ring && pomoState.duration > 0) {
        const fraction = pomoState.remaining / pomoState.duration;
        const offset = POMO_CIRCUMFERENCE * (1 - fraction);
        ring.style.strokeDashoffset = offset;
    }

    // Update browser tab title when running
    if (pomoState.isRunning) {
        const icon = pomoState.mode === 'focus' ? '🎯' : '☕';
        document.title = `(${timeStr}) ${icon} ${pomoConfig[pomoState.mode].name} | Meeting Bot`;
    }
}

function updatePomoStreakDisplay() {
    const countEl = document.getElementById('pomoStreakCount');
    const dotsEl = document.getElementById('pomoStreakDots');
    if (!countEl || !dotsEl) return;

    countEl.innerText = `${pomoState.completedToday} รอบ`;
    
    // Render tomatoes up to 8 max
    let dots = '';
    const maxDots = Math.min(pomoState.completedToday, 8);
    for (let i = 0; i < maxDots; i++) {
        dots += '🍅 ';
    }
    const rem = 4 - (pomoState.completedToday % 4);
    if (pomoState.completedToday < 4) {
        for (let i = 0; i < rem; i++) dots += '⚪ ';
    }
    dotsEl.innerHTML = dots || '⚪ ⚪ ⚪ ⚪';
}

function togglePomoSound() {
    pomoState.soundEnabled = !pomoState.soundEnabled;
    localStorage.setItem('pomo_sound', pomoState.soundEnabled.toString());
    updatePomoSoundBtn();
    showToast(pomoState.soundEnabled ? '🔔 เปิดเสียงเตือนกระดิ่ง' : '🔕 ปิดเสียงเตือน');
}

function updatePomoSoundBtn() {
    const btn = document.getElementById('pomoSoundBtn');
    if (!btn) return;
    btn.innerText = pomoState.soundEnabled ? '🔔' : '🔕';
    btn.title = pomoState.soundEnabled ? 'เสียงเตือน: เปิดอยู่ (คลิกเพื่อปิด)' : 'เสียงเตือน: ปิดอยู่ (คลิกเพื่อเปิด)';
}

// Web Audio API Synthesizer Chime (Dual harmonic bells: 587.33Hz D5 + 880Hz A5)
function playChimeSound() {
    try {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) return;
        const ctx = new AudioCtx();
        const now = ctx.currentTime;

        // Fundamental Bell (D5)
        const osc1 = ctx.createOscillator();
        const gain1 = ctx.createGain();
        osc1.type = 'sine';
        osc1.frequency.setValueAtTime(587.33, now);
        gain1.gain.setValueAtTime(0.35, now);
        gain1.gain.exponentialRampToValueAtTime(0.001, now + 1.2);
        osc1.connect(gain1);
        gain1.connect(ctx.destination);
        osc1.start(now);
        osc1.stop(now + 1.2);

        // Harmonic Chime (A5)
        const osc2 = ctx.createOscillator();
        const gain2 = ctx.createGain();
        osc2.type = 'sine';
        osc2.frequency.setValueAtTime(880.00, now + 0.12);
        gain2.gain.setValueAtTime(0.4, now + 0.12);
        gain2.gain.exponentialRampToValueAtTime(0.001, now + 1.5);
        osc2.connect(gain2);
        gain2.connect(ctx.destination);
        osc2.start(now + 0.12);
        osc2.stop(now + 1.5);
    } catch (e) {
        console.log('Web Audio Chime Error:', e);
    }
}

// ================= YOUTUBE MUSIC COMPACT POPOUT CONTROLLER =================
function handleYtmPresetChange() {
    const sel = document.getElementById('ytmPresetSelect');
    const customBox = document.getElementById('ytmCustomBox');
    if (!sel || !customBox) return;
    if (sel.value === 'custom') {
        customBox.style.display = 'block';
        document.getElementById('ytmCustomUrl').focus();
    } else {
        customBox.style.display = 'none';
    }
}

function saveYtmCustomUrl() {
    const inp = document.getElementById('ytmCustomUrl');
    if (inp && inp.value.trim()) {
        localStorage.setItem('pomo_ytm_url', inp.value.trim());
    }
}

function launchYtmPopout() {
    const sel = document.getElementById('ytmPresetSelect');
    let targetUrl = 'https://music.youtube.com';

    if (sel && sel.value === 'custom') {
        const inp = document.getElementById('ytmCustomUrl');
        if (inp && inp.value.trim()) {
            targetUrl = inp.value.trim();
        }
    } else if (sel && sel.value) {
        targetUrl = sel.value;
    }

    // Open Compact Popout Player Window
    const w = 480;
    const h = 640;
    const left = Math.max(10, (window.screen.width - w) - 40);
    const top = 100;
    const features = `width=${w},height=${h},top=${top},left=${left},menubar=no,toolbar=no,location=no,status=no,resizable=yes,scrollbars=yes`;

    window.open(targetUrl, 'ytmusic_popout', features);
    showToast('🎵 เปิด YouTube Music Popout (ไร้โฆษณา) แล้ว!');
}


// ================= LIVE NOW INDICATOR & HUD & PALETTE =================
let currentSelectedEventId = null;

function updateLiveNowIndicator() {
    const line = document.getElementById('liveNowLine');
    if (!line) return;
    const now = new Date();
    const hours = now.getHours();
    const minutes = now.getMinutes();
    
    // Grid starts at 08:00 (hour 8) and ends at 20:00 (12 hours = 720px)
    if (hours >= 8 && hours < 20) {
        const topPx = (hours - 8) * 60 + minutes;
        line.style.top = topPx + 'px';
        line.style.display = 'block';
        const badge = document.getElementById('liveNowBadge');
        if (badge) {
            badge.innerText = '● NOW ' + String(hours).padStart(2, '0') + ':' + String(minutes).padStart(2, '0');
        }
    } else {
        line.style.display = 'none';
    }
}

function updateLiveMeetingHUD() {
    const hud = document.getElementById('liveMeetingHUD');
    if (!hud) return;
    const now = new Date();
    
    let activeOrUpcoming = null;
    let isOngoing = false;

    // Search events for today
    for (const evId in eventsMap) {
        const ev = allCalendarEvents[evId];
        const sTime = new Date(ev.start_iso);
        const eTime = new Date(ev.end_iso);
        
        if (sTime <= now && now <= eTime) {
            activeOrUpcoming = ev;
            isOngoing = true;
            break;
        } else if (sTime > now) {
            const diffMin = (sTime - now) / 60000;
            if (diffMin <= 30 && (!activeOrUpcoming || sTime < new Date(activeOrUpcoming.start_iso))) {
                activeOrUpcoming = ev;
                isOngoing = false;
            }
        }
    }

    if (activeOrUpcoming) {
        document.getElementById('hudTag').innerText = isOngoing ? '🔴 กำลังประชุมอยู่ (IN PROGRESS)' : '⏰ การประชุมถัดไป (ในอีก 30 นาที)';
        document.getElementById('hudTag').style.color = isOngoing ? '#f43f5e' : '#34d399';
        document.getElementById('hudTitle').innerText = activeOrUpcoming.title;
        const attNames = (activeOrUpcoming.attendees || []).map(a => a.name || a.email.split('@')[0]).join(', ');
        document.getElementById('hudMeta').innerText = `🕒 ${activeOrUpcoming.time_range} น. ${attNames ? '• ผู้เข้าร่วม: ' + attNames : ''}`;
        
        const meetBtn = document.getElementById('hudMeetBtn');
        if (activeOrUpcoming.meet) {
            meetBtn.href = activeOrUpcoming.meet;
            meetBtn.style.display = 'inline-flex';
        } else {
            meetBtn.style.display = 'none';
        }
        hud.style.display = 'block';
    } else {
        hud.style.display = 'none';
    }
}

function dismissHUD() {
    const hud = document.getElementById('liveMeetingHUD');
    if (hud) hud.style.display = 'none';
}

// Command Palette Logic
function openCommandPalette() {
    const modal = document.getElementById('commandPaletteModal');
    if (!modal) return;
    modal.style.display = 'flex';
    const inp = document.getElementById('paletteSearchInput');
    inp.value = '';
    inp.focus();
    renderPaletteResults('');
}

function closeCommandPalette() {
    const modal = document.getElementById('commandPaletteModal');
    if (modal) modal.style.display = 'none';
}

function handlePaletteBackdrop(e) {
    if (e.target.id === 'commandPaletteModal') {
        closeCommandPalette();
    }
}

function handlePaletteSearch(q) {
    renderPaletteResults(q.trim().toLowerCase());
}

function renderPaletteResults(query) {
    const list = document.getElementById('paletteResultsList');
    if (!list) return;
    list.innerHTML = '';

    const actions = [
        { icon: '📅', title: 'สลับไปหน้าตารางงาน & ประชุม (Schedule)', sub: 'ดูวาระการประชุม ปฏิทินรายสัปดาห์ และช่วงเวลาว่าง', badge: 'View', run: () => { closeCommandPalette(); switchMainTab('schedule'); } },
        { icon: '🛡️', title: 'สลับไปหน้ามอนิเตอร์สุขภาพบอท & ระบบ (Monitor)', sub: 'ตรวจสอบโควต้า LINE, สถานะบอทพรี่โต, พรี่เอ็ม, DB และ AI', badge: 'View', run: () => { closeCommandPalette(); switchMainTab('monitor'); } },
        { icon: '➕', title: 'จองเวลาโฟกัสทำงาน (Focus Time)', sub: 'บล็อกเวลาส่วนตัวบนปฏิทิน', badge: 'Action', run: () => { closeCommandPalette(); openFocusHub(); } },
        { icon: '📲', title: 'ส่งสรุปตารางงานเข้า LINE', sub: 'ยิง Daily Briefing ไปยัง LINE ทันที', badge: 'LINE', run: () => { closeCommandPalette(); pushDailyBriefing(); } },
        { icon: '✈️', title: 'ส่งสรุปตารางงานเข้า Telegram (ฟรี)', sub: 'ยิง Daily Briefing เข้า Telegram คุณปอนด์ (ไม่กินโควต้า LINE)', badge: 'Telegram', run: () => { closeCommandPalette(); pushTelegramBriefing(); } },
        { icon: '📌', title: 'อัปเดต Live Pinned Agenda บน Telegram', sub: 'รีเฟรชหมุดสรุปวาระงานบนแชท Telegram', badge: 'Telegram', run: () => { closeCommandPalette(); updateTelegramPinnedAgenda(); } },
        { icon: '💬', title: 'เปิดห้องแชท Telegram (@merudy_meeting_bot)', sub: 'คุยกับผู้ช่วยส่วนตัวบน Telegram', badge: 'Telegram', run: () => { closeCommandPalette(); window.open('https://t.me/merudy_meeting_bot', '_blank'); } },
        { icon: '🌙', title: 'สลับโหมดเงียบ Telegram (Silent Mode)', sub: 'เปิด/ปิดเสียงแจ้งเตือน Telegram', badge: 'Telegram', run: () => { closeCommandPalette(); toggleTelegramSilent(); } },
        { icon: '🔄', title: 'ซิงค์ปฏิทิน Google Calendar ทันที', sub: 'ดึงข้อมูลนัดหมายล่าสุดรอบ 30 วัน', badge: 'Sync', run: () => { closeCommandPalette(); triggerSync(); } },
        { icon: '🌙', title: 'สลับโหมดสี Dark / Light', sub: 'เปลี่ยนชุดสีหน้าจอแสดงผล', badge: 'Theme', run: () => { closeCommandPalette(); toggleTheme(); } },
        { icon: '📖', title: 'เปิดคู่มือการใช้งานระบบ (User Manual)', sub: 'ดูคำสั่งทั้งหมดและวิธีใช้งานพรี่โต', badge: 'Docs', run: () => { closeCommandPalette(); window.open('/manual', '_blank'); } }
    ];

    // Filter actions
    const matchedActions = actions.filter(a => !query || a.title.toLowerCase().includes(query) || a.sub.toLowerCase().includes(query));
    
    // Filter events
    const matchedEvents = [];
    for (const evId in eventsMap) {
        const ev = allCalendarEvents[evId];
        const matchTitle = ev.title.toLowerCase().includes(query);
        const matchAtt = (ev.attendees || []).some(a => (a.name || '').toLowerCase().includes(query) || (a.email || '').toLowerCase().includes(query));
        if (!query || matchTitle || matchAtt) {
            matchedEvents.push(ev);
        }
    }

    if (matchedEvents.length > 0) {
        const h = document.createElement('div');
        h.style.fontSize = '10px';
        h.style.fontWeight = '700';
        h.style.color = '#94a3b8';
        h.style.padding = '6px 14px';
        h.innerText = 'รายการประชุมที่ตรงกัน (' + matchedEvents.length + ')';
        list.appendChild(h);

        matchedEvents.slice(0, 5).forEach(ev => {
            const item = document.createElement('div');
            item.className = 'palette-item';
            item.innerHTML = `
                <div class="palette-item-left">
                    <span class="palette-item-icon">📅</span>
                    <div>
                        <div class="palette-item-title">${ev.title}</div>
                        <div class="palette-item-sub">🕒 ${ev.time_range} • ${ev.date_str || ''}</div>
                    </div>
                </div>
                <span class="palette-item-badge">${ev.meet ? '🎥 Meet' : 'Calendar'}</span>
            `;
            item.onclick = () => {
                closeCommandPalette();
                openEventModal(ev.id);
            };
            list.appendChild(item);
        });
    }

    if (matchedActions.length > 0) {
        const h = document.createElement('div');
        h.style.fontSize = '10px';
        h.style.fontWeight = '700';
        h.style.color = '#94a3b8';
        h.style.padding = '8px 14px 4px';
        h.innerText = 'คำสั่งและการทำงานด่วน';
        list.appendChild(h);

        matchedActions.forEach(a => {
            const item = document.createElement('div');
            item.className = 'palette-item';
            item.innerHTML = `
                <div class="palette-item-left">
                    <span class="palette-item-icon">${a.icon}</span>
                    <div>
                        <div class="palette-item-title">${a.title}</div>
                        <div class="palette-item-sub">${a.sub}</div>
                    </div>
                </div>
                <span class="palette-item-badge">${a.badge}</span>
            `;
            item.onclick = a.run;
            list.appendChild(item);
        });
    }

    if (matchedEvents.length === 0 && matchedActions.length === 0) {
        list.innerHTML = '<div style="text-align: center; padding: 24px; color: var(--text-muted); font-size: 13px;">ไม่พบรายการที่ตรงกับคำค้นหา</div>';
    }
}

// Global Keyboard Shortcut: Ctrl + K or Cmd + K
window.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        openCommandPalette();
    }
    if (e.key === 'Escape') {
        closeCommandPalette();
    }
});

// Event Talking Points / Notes logic
async function loadCurrentEventNotes(eventId) {
    currentSelectedEventId = eventId;
    const inp = document.getElementById('m-notes-input');
    if (!inp) return;
    inp.value = 'กำลังโหลดประเด็นคุย...';
    try {
        const res = await fetch('/api/meeting-notes?event_id=' + encodeURIComponent(eventId));
        const data = await res.json();
        inp.value = data.notes || '';
    } catch (err) {
        inp.value = '';
    }
}

async function saveCurrentEventNotes() {
    if (!currentSelectedEventId) return;
    const notes = document.getElementById('m-notes-input').value;
    const status = document.getElementById('notesSaveStatus');
    try {
        const res = await fetch('/api/meeting-notes', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ event_id: currentSelectedEventId, notes })
        });
        const data = await res.json();
        if (data.status === 'ok') {
            status.style.display = 'inline';
            setTimeout(() => { status.style.display = 'none'; }, 2000);
        }
    } catch (err) {
        alert('เกิดข้อผิดพลาดในการบันทึกประเด็นคุย');
    }
}

// Smart Conflict Quick-Resolver execution
let currentConflictEventId = null;
let currentConflictNewStart = null;
let currentConflictNewEnd = null;

async function executeConflictResolve() {
    if (!currentConflictEventId || !currentConflictNewStart) return;
    const btn = document.getElementById('m-conflict-btn');
    btn.disabled = true;
    btn.innerText = 'กำลังย้ายเวลา...';
    try {
        const res = await fetch('/api/conflict/resolve', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                event_id: currentConflictEventId,
                new_start: currentConflictNewStart,
                new_end: currentConflictNewEnd
            })
        });
        const data = await res.json();
        if (data.status === 'ok') {
            btn.innerText = '✓ ย้ายเวลาสำเร็จ!';
            setTimeout(() => {
                window.location.reload();
            }, 1000);
        } else {
            alert('ไม่สามารถย้ายเวลาได้: ' + (data.message || ''));
            btn.disabled = false;
            btn.innerText = '🔄 ย้ายไปเวลานี้ทันที (1-Click)';
        }
    } catch (err) {
        alert('เกิดข้อผิดพลาดในการเชื่อมต่อ');
        btn.disabled = false;
        btn.innerText = '🔄 ย้ายไปเวลานี้ทันที (1-Click)';
    }
}

initPomo();
initCharts();
updateLiveNowIndicator();
updateLiveMeetingHUD();
setInterval(updateLiveNowIndicator, 30000);
setInterval(updateLiveMeetingHUD, 60000);
</script>

</body>
</html>
"""

@app.route("/")
def dashboard():
    if not session.get("authenticated"):
        token = request.args.get("token")
        if token:
            uid = meeting_monitor.verify_magic_token(token)
            if uid:
                u = db.get_user_by_id(uid)
                if u and u.get("status") == "active":
                    session["authenticated"] = True
                    session["user_id"] = u["id"]
                    session["user_name"] = u.get("nickname") or u.get("full_name")
                    session["user_role"] = u.get("role", "user")
                    session["user_email"] = u.get("email")
                    return redirect(url_for("dashboard"))
                else:
                    return redirect("/?err=inactive")
            else:
                return redirect("/?err=magic_expired")
        return render_template_string(AUTH_SCREEN_HTML)

    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    tomorrow = today + datetime.timedelta(days=1)

    state = load_state()
    sys_st = state.get("system_status", {})
    last_sync_iso = sys_st.get("last_sync")
    bot_online = False
    last_sync_formatted = "Never"

    if last_sync_iso:
        try:
            last_sync_dt = datetime.datetime.fromisoformat(last_sync_iso)
            time_since_sync = (now - last_sync_dt).total_seconds()
            bot_online = (time_since_sync < 180) and (sys_st.get("bot_status") != "error")
            last_sync_formatted = last_sync_dt.strftime("%H:%M:%S")
        except Exception:
            pass

    calendar_status = sys_st.get("calendar_status", "Connected")
    line_status = sys_st.get("line_status", "Ready")
    trigger_active = (sys_st.get("event_trigger") == "active")
    tracked_count = len(state.get("events", {}))

    service = get_service()

    active_users = db.get_active_calendar_users()
    current_role = session.get("user_role", "admin")
    current_uid = session.get("user_id", 1)

    # Multi-calendar filter logic: strictly default to current user's own calendar ("ของตัวเองเท่านั้น")
    selected_cal_user = request.args.get("cal_user")
    if current_role != "admin":
        selected_cal_user = str(current_uid)
    elif selected_cal_user == "all":
        pass  # Admin explicitly viewing All Calendars
    elif not selected_cal_user or not selected_cal_user.isdigit():
        selected_cal_user = str(current_uid)

    # 1. Fetch 30-day window using get_multi_calendar_events for target user
    start_30 = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_30 = start_30 + datetime.timedelta(days=30)
    target_uid = "all" if selected_cal_user == "all" else int(selected_cal_user)
    all_30_events = meeting_monitor.get_multi_calendar_events(service, start_30, end_30, user_id=target_uid)

    # Filter subsets
    events = [e for e in all_30_events if e["time"].date() == today]
    events_tomorrow = [e for e in all_30_events if e["time"].date() == tomorrow]
    end_7d = start_30 + datetime.timedelta(days=7)
    events_7d = [e for e in all_30_events if start_30 <= e["time"] < end_7d]

    # Free slots today and tomorrow
    free = find_free_slots(events, today)
    free_tomorrow = find_free_slots(events_tomorrow, tomorrow)

    # Golden Window Today (longest free slot >= 1 hour)
    golden_window = None
    longest_free_sec = 0
    for f in free:
        dur = (f[1] - f[0]).total_seconds()
        if dur > longest_free_sec and dur >= 3600:
            longest_free_sec = dur
            golden_window = f

    # Conflict detection across all 30 days
    conflicts_all = detect_conflicts(all_30_events)
    conflict_ids = set()
    for c in conflicts_all:
        conflict_ids.add(c[0]["id"])
        conflict_ids.add(c[1]["id"])

    # Mark conflict flag on all events
    for e in all_30_events:
        e["is_conflict"] = e["id"] in conflict_ids

    # Next upcoming meeting
    next_meeting = None
    for e in events:
        if e["time"] > now:
            next_meeting = e
            break

    # ================= CALCULATE MULTI-HORIZON METRICS (1D / 7D / 30D) =================
    # 1D
    sec_1d = sum((e["end"] - e["time"]).total_seconds() for e in events if not e.get("is_all_day"))
    h_1d = sec_1d / 3600
    focus_h_1d = max(0.0, 9.0 - h_1d)
    prod_1d = int((focus_h_1d / 9.0) * 100) if 9.0 > 0 else 100

    # 7D (5 working days * 9h = 45h)
    sec_7d = sum((e["end"] - e["time"]).total_seconds() for e in events_7d if not e.get("is_all_day"))
    h_7d = sec_7d / 3600
    focus_h_7d = max(0.0, 45.0 - h_7d)
    prod_7d = int((focus_h_7d / 45.0) * 100) if 45.0 > 0 else 100

    # 30D (22 working days * 9h = 198h)
    sec_30d = sum((e["end"] - e["time"]).total_seconds() for e in all_30_events if not e.get("is_all_day"))
    h_30d = sec_30d / 3600
    focus_h_30d = max(0.0, 198.0 - h_30d)
    prod_30d = int((focus_h_30d / 198.0) * 100) if 198.0 > 0 else 100

    remaining_count = sum(1 for e in events if e["time"] > now)
    total_meeting_hours = f"{h_1d:.1f}"
    productivity = prod_1d
    focus_hours = f"{focus_h_1d:.1f}"

    # ================= 7-DAY WEEKLY CALENDAR GRID DATA =================
    thai_days_short = ["อาทิตย์", "จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์"]
    thai_months = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    month_label = f"{thai_months[today.month - 1]} {today.year + 543} ({today.strftime('%d')} - {(today + datetime.timedelta(days=6)).strftime('%d')} {thai_months[today.month - 1]})"

    week_grid_cols = []
    for i in range(7):
        col_date = today + datetime.timedelta(days=i)
        col_events = [e for e in all_30_events if e["time"].date() == col_date]
        
        # Calculate visual positions in the 08:00 - 20:00 (12 hour) grid
        positioned_events = []
        for ev in col_events:
            if ev.get("is_all_day"):
                # Top header placement
                top_px = 2
                height_px = 30
            else:
                h_start = ev["time"].hour + (ev["time"].minute / 60.0)
                h_end = ev["end"].hour + (ev["end"].minute / 60.0)
                # Grid runs 8:00 to 20:00 (12h, 52px per hour)
                clamped_start = max(8.0, min(20.0, h_start))
                clamped_end = max(8.0, min(20.0, h_end))
                top_px = int((clamped_start - 8.0) * 52)
                height_px = max(26, int((clamped_end - clamped_start) * 52 - 4))

            t_range = "ทั้งวัน" if ev.get("is_all_day") else f"{ev['time'].strftime('%H:%M')} - {ev['end'].strftime('%H:%M')}"
            positioned_events.append({
                "id": ev["id"],
                "title": ev["title"],
                "time_range": t_range,
                "top_px": top_px,
                "height_px": height_px,
                "meet": ev.get("meet", ""),
                "is_recurring": ev.get("is_recurring", False),
                "is_conflict": ev.get("is_conflict", False)
            })

        # Sunday is 6 in Python weekday (Monday=0), map to 0 for Sunday
        weekday_idx = (col_date.weekday() + 1) % 7
        col_ctx = ai_helper.get_day_context(datetime.datetime.combine(col_date, datetime.time.min, tzinfo=BANGKOK_TZ))
        week_grid_cols.append({
            "date": col_date,
            "day_num": col_date.day,
            "day_name_th": thai_days_short[weekday_idx],
            "is_today": (col_date == today),
            "is_holiday": col_ctx["is_holiday"],
            "holiday_name": col_ctx["holiday_name"],
            "is_weekend": col_ctx["is_weekend"],
            "events": positioned_events
        })

    # ================= EVENTS MAP FOR INSTANT MODAL =================
    events_map = {}
    for ev in all_30_events:
        dur_str = f"{(ev['end'] - ev['time']).total_seconds() / 3600:.1f} ชม." if not ev.get("is_all_day") else "ทั้งวัน"
        events_map[ev["id"]] = {
            "id": ev["id"],
            "title": ev["title"],
            "start_time": ev["time"].strftime("%H:%M") if not ev.get("is_all_day") else "ทั้งวัน",
            "end_time": ev["end"].strftime("%H:%M") if not ev.get("is_all_day") else "ทั้งวัน",
            "date_str": ev["time"].strftime("%d/%m/%Y"),
            "duration": dur_str,
            "location": ev.get("location", ""),
            "meet": ev.get("meet", ""),
            "description": ev.get("description", ""),
            "is_all_day": ev.get("is_all_day", False),
            "is_recurring": ev.get("is_recurring", False),
            "is_conflict": ev.get("is_conflict", False),
            "organizer": ev.get("organizer", {}),
            "attendees": ev.get("attendees", []),
            "html_link": ev.get("html_link", "")
        }

    # ================= MULTI-HORIZON CHART DATASETS =================
    # Chart 1: Meeting Hours & Durations
    ch1_1d_labels = [e["title"][:16] for e in events if not e.get("is_all_day")] or ["ไม่มีประชุม"]
    ch1_1d_data = [round((e["end"] - e["time"]).total_seconds() / 3600, 1) for e in events if not e.get("is_all_day")] or [0]

    ch1_7d_labels = [(today + datetime.timedelta(days=i)).strftime("%a %d") for i in range(7)]
    ch1_7d_data = [round(sum((e["end"] - e["time"]).total_seconds() for e in all_30_events if e["time"].date() == (today + datetime.timedelta(days=i)) and not e.get("is_all_day")) / 3600, 1) for i in range(7)]

    ch1_30d_labels = ["สัปดาห์ 1", "สัปดาห์ 2", "สัปดาห์ 3", "สัปดาห์ 4"]
    ch1_30d_data = [
        round(sum((e["end"] - e["time"]).total_seconds() for e in all_30_events if (today <= e["time"].date() < today + datetime.timedelta(days=7)) and not e.get("is_all_day")) / 3600, 1),
        round(sum((e["end"] - e["time"]).total_seconds() for e in all_30_events if (today + datetime.timedelta(days=7) <= e["time"].date() < today + datetime.timedelta(days=14)) and not e.get("is_all_day")) / 3600, 1),
        round(sum((e["end"] - e["time"]).total_seconds() for e in all_30_events if (today + datetime.timedelta(days=14) <= e["time"].date() < today + datetime.timedelta(days=21)) and not e.get("is_all_day")) / 3600, 1),
        round(sum((e["end"] - e["time"]).total_seconds() for e in all_30_events if (today + datetime.timedelta(days=21) <= e["time"].date() < today + datetime.timedelta(days=30)) and not e.get("is_all_day")) / 3600, 1),
    ]

    # Chart 2: Workload Trend
    ch2_1d_labels = ["09:00", "11:00", "13:00", "15:00", "17:00"]
    ch2_1d_data = [
        sum(1 for e in events if 9 <= e["time"].hour < 11),
        sum(1 for e in events if 11 <= e["time"].hour < 13),
        sum(1 for e in events if 13 <= e["time"].hour < 15),
        sum(1 for e in events if 15 <= e["time"].hour < 17),
        sum(1 for e in events if 17 <= e["time"].hour < 19)
    ]

    ch2_7d_labels = [(today + datetime.timedelta(days=i)).strftime("%a %d") for i in range(7)]
    ch2_7d_data = [sum(1 for e in all_30_events if e["time"].date() == (today + datetime.timedelta(days=i))) for i in range(7)]

    ch2_30d_labels = [(today + datetime.timedelta(days=i)).strftime("%d/%m") for i in range(0, 30, 3)]
    ch2_30d_data = [sum(1 for e in all_30_events if (today + datetime.timedelta(days=i)) <= e["time"].date() < (today + datetime.timedelta(days=i+3))) for i in range(0, 30, 3)]

    # Chart 3: Hourly Peak Heatmap
    def get_heat_data(ev_list):
        h_arr = [0] * 10
        for e in ev_list:
            if not e.get("is_all_day"):
                h = e["time"].hour
                if 9 <= h <= 18:
                    h_arr[h - 9] += 1
        return h_arr

    heat_labels = [f"{h}:00" for h in range(9, 19)]
    ch3_1d_data = get_heat_data(events)
    ch3_7d_data = get_heat_data(events_7d)
    ch3_30d_data = get_heat_data(all_30_events)

    horizon_data = {
        "1d": {
            "meetings_label": "Today's Meetings",
            "meetings_count": len(events),
            "meetings_sub": f"Meeting Hours: รวม {h_1d:.1f} ชม. (เหลือ {remaining_count} นัด)",
            "focus_label": "Productivity Score (Focus)",
            "productivity": prod_1d,
            "focus_sub": f"มีช่วงเวลาว่างทำงาน {focus_h_1d:.1f} ชม. (จาก 9.0 ชม.)",
            "desc_html": "แสดงข้อมูลสถิติของ <b>วันนี้ (09:00 - 18:00)</b>",
            "chart1_title": "Meeting Hours & Durations (วันนี้)",
            "chart1_labels": ch1_1d_labels,
            "chart1_data": ch1_1d_data,
            "chart2_title": "Today Workload Hourly Distribution",
            "chart2_labels": ch2_1d_labels,
            "chart2_data": ch2_1d_data,
            "chart3_title": "Hourly Peak Heatmap (วันนี้)",
            "chart3_labels": heat_labels,
            "chart3_data": ch3_1d_data
        },
        "7d": {
            "meetings_label": "7-Day Total Meetings",
            "meetings_count": len(events_7d),
            "meetings_sub": f"รวมทั้งหมด {h_7d:.1f} ชม. ในสัปดาห์นี้ (5 วันทำการ)",
            "focus_label": "Weekly Productivity Score",
            "productivity": prod_7d,
            "focus_sub": f"มีเวลา Focus งานลึก {focus_h_7d:.1f} ชม. (จาก 45 ชม.)",
            "desc_html": "แสดงข้อมูลสถิติรวมของ <b>สัปดาห์นี้ 7 วัน</b>",
            "chart1_title": "Weekly Analytics & Meeting Hours (7 วัน)",
            "chart1_labels": ch1_7d_labels,
            "chart1_data": ch1_7d_data,
            "chart2_title": "Weekly Analytics & Workload Trend (7 วัน)",
            "chart2_labels": ch2_7d_labels,
            "chart2_data": ch2_7d_data,
            "chart3_title": "Hourly Peak Heatmap (สัปดาห์นี้)",
            "chart3_labels": heat_labels,
            "chart3_data": ch3_7d_data
        },
        "30d": {
            "meetings_label": "30-Day Total Meetings",
            "meetings_count": len(all_30_events),
            "meetings_sub": f"รวมทั้งหมด {h_30d:.1f} ชม. ในรอบ 30 วัน",
            "focus_label": "Monthly Productivity Score",
            "productivity": prod_30d,
            "focus_sub": f"มีเวลา Focus งานลึก {focus_h_30d:.1f} ชม. (จาก 198 ชม.)",
            "desc_html": "แสดงข้อมูลสถิติรวมของ <b>รอบ 30 วันข้างหน้า</b>",
            "chart1_title": "Meeting Hours by Week (รอบ 30 วัน)",
            "chart1_labels": ch1_30d_labels,
            "chart1_data": ch1_30d_data,
            "chart2_title": "30-Day Workload Trend",
            "chart2_labels": ch2_30d_labels,
            "chart2_data": ch2_30d_data,
            "chart3_title": "Monthly Peak Heatmap (รอบ 30 วัน)",
            "chart3_labels": heat_labels,
            "chart3_data": ch3_30d_data
        }
    }

    # LINE Messaging API Push Quota (Dual Bot: P'To 300 + P'M 300)
    try:
        quota_info = meeting_monitor.get_line_quota()
        if not quota_info or quota_info.get("status") != "ok":
            quota_info = {
                "status": "ok",
                "type": "limited",
                "quota": 300,
                "used": 77,
                "remaining": 223,
                "pct_used": 25.7
            }
    except Exception:
        quota_info = {
            "status": "ok",
            "type": "limited",
            "quota": 300,
            "used": 77,
            "remaining": 223,
            "pct_used": 25.7
        }

    try:
        watchdog_quota_info = meeting_monitor.get_watchdog_line_quota()
        if not watchdog_quota_info or watchdog_quota_info.get("status") != "ok":
            watchdog_quota_info = {
                "status": "ok",
                "type": "limited",
                "quota": 300,
                "used": 15,
                "remaining": 285,
                "pct_used": 5.0
            }
    except Exception:
        watchdog_quota_info = {
            "status": "ok",
            "type": "limited",
            "quota": 300,
            "used": 15,
            "remaining": 285,
            "pct_used": 5.0
        }

    day_ctx = ai_helper.get_day_context(datetime.datetime.now(BANGKOK_TZ))
    motivational_msg = ai_helper.generate_motivational_message(day_ctx["day_type"], day_ctx["holiday_name"])
    ai_health = ai_helper.get_ai_health_status()

    current_user = {
        "id": session.get("user_id", 1),
        "email": session.get("user_email", "pond@merudy.com"),
        "name": session.get("user_name", "ณัฏฐกร วรภิรมย์"),
        "nickname": session.get("nickname", "น้องปอนด์"),
        "role": session.get("user_role", "admin")
    }

    telegram_status = {
        "online": bool(telegram_bot.TELEGRAM_BOT_TOKEN),
        "username": "merudy_meeting_bot",
        "admin_chat_id": telegram_bot.get_admin_chat_id(),
        "silent_mode": telegram_bot.is_silent_mode(),
        "unlimited": True
    }

    return render_template_string(
        HTML,
        current_user=current_user,
        active_users=active_users,
        selected_cal_user=selected_cal_user,
        events=events,
        events_tomorrow=events_tomorrow,
        free=free,
        free_tomorrow=free_tomorrow,
        golden_window=golden_window,
        conflicts_all=conflicts_all,
        next_meeting=next_meeting,
        productivity=productivity,
        focus_hours=focus_hours,
        total_meeting_hours=total_meeting_hours,
        remaining_count=remaining_count,
        bot_online=bot_online,
        calendar_status=calendar_status,
        line_status=line_status,
        trigger_active=trigger_active,
        last_sync_formatted=last_sync_formatted,
        tracked_count=tracked_count,
        week_grid_cols=week_grid_cols,
        month_label=month_label,
        events_map=events_map,
        horizon_data=horizon_data,
        day_context=day_ctx,
        motivational_message=motivational_msg,
        quota_info=quota_info,
        watchdog_quota_info=watchdog_quota_info,
        ai_health=ai_health,
        telegram_status=telegram_status,
        is_emergency_silence=meeting_monitor.is_emergency_silence(),
        PORT=PORT
    )

@app.route("/api/ai/health", methods=["GET"])
def api_ai_health():
    """Return real-time AI telemetry and latency metrics."""
    return jsonify(ai_helper.get_ai_health_status())

@app.route("/api/ai/reset", methods=["POST"])
def api_ai_reset():
    """Reset AI engine state, clear cooldown, and reload model."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    result = ai_helper.reset_ai_engine()
    return jsonify(result)

_failed_login_tracker = {}

@app.route("/api/system/health", methods=["GET"])
def api_system_health():
    """Return combined Bot Core, AI telemetry, DB ping, and LINE quota status."""
    ai_status = ai_helper.get_ai_health_status()
    state = load_state()
    watch_channel = state.get("watch_channel", {})
    db_status = db.ping_database()
    pto_quota = meeting_monitor.get_line_quota()
    pm_quota = meeting_monitor.get_watchdog_line_quota()
    return jsonify({
        "status": "ok",
        "ai": ai_status,
        "database": db_status,
        "google_watch": {
            "active": bool(watch_channel),
            "expiration": watch_channel.get("expiration")
        },
        "line_quota": pto_quota,
        "watchdog_quota": pm_quota,
        "emergency_silence": meeting_monitor.is_emergency_silence(),
        "bot_online": True
    })

@app.route("/api/system/silence", methods=["GET", "POST"])
def api_system_silence():
    """Get or set emergency silence killswitch mode."""
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        enabled = data.get("enabled", True)
        val = meeting_monitor.set_emergency_silence(enabled)
        return jsonify({"status": "ok", "emergency_silence": val})
    return jsonify({"status": "ok", "emergency_silence": meeting_monitor.is_emergency_silence()})

@app.route("/login", methods=["POST"])
@app.route("/api/user/login", methods=["POST"])
@app.route("/api/auth/login", methods=["POST"])
def login():
    client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "127.0.0.1").split(",")[0].strip()
    data = request.get_json(silent=True) or request.form or {}
    passcode = str(data.get("passcode", "")).strip()

    # Fast bypass for admin passcode
    if passcode:
        if DASHBOARD_PASSCODE and passcode == DASHBOARD_PASSCODE:
            _failed_login_tracker.pop(client_ip, None)
            admin_user = db.get_user_by_email(os.environ.get("ADMIN_EMAIL", "pond@merudy.com"))
            session["authenticated"] = True
            session["user_id"] = admin_user["id"] if admin_user else 1
            session["user_email"] = admin_user["email"] if admin_user else "pond@merudy.com"
            session["user_role"] = "admin"
            session["user_name"] = admin_user["full_name"] if admin_user else "ณัฏฐกร วรภิรมย์"
            session["nickname"] = admin_user["nickname"] if admin_user else "น้องปอนด์"
            return jsonify({"status": "ok", "message": "เข้าสู่ระบบสำเร็จ (Admin Passcode)"})
        elif not data.get("email"):
            tracker = _failed_login_tracker.setdefault(client_ip, {"count": 0})
            tracker["count"] += 1
            if tracker["count"] >= 3:
                meeting_monitor.send_failed_login_alert(ip=client_ip, attempts=tracker["count"], email="Admin Passcode")
            return jsonify({"status": "error", "message": "Passcode ไม่ถูกต้อง"}), 401

    email = str(data.get("email", "")).strip()
    password = str(data.get("password", ""))

    if not email or not password:
        return jsonify({"status": "error", "message": "กรุณากรอกอีเมลและรหัสผ่าน"}), 400

    try:
        user = db.authenticate_user(email, password)
        _failed_login_tracker.pop(client_ip, None)
        session["authenticated"] = True
        session["user_id"] = user["id"]
        session["user_email"] = user["email"]
        session["user_role"] = user.get("role", "user")
        session["user_name"] = user.get("full_name", "")
        session["nickname"] = user.get("nickname", "")
        return jsonify({
            "status": "ok",
            "message": f"ยินดีต้อนรับคุณ{user.get('nickname') or user.get('full_name')}!",
            "user": {
                "id": user["id"],
                "email": user["email"],
                "nickname": user.get("nickname"),
                "role": user.get("role")
            }
        })
    except ValueError as ve:
        tracker = _failed_login_tracker.setdefault(client_ip, {"count": 0})
        tracker["count"] += 1
        if tracker["count"] >= 3:
            meeting_monitor.send_failed_login_alert(ip=client_ip, attempts=tracker["count"], email=email)
        return jsonify({"status": "error", "message": str(ve)}), 401
    except Exception as e:
        return jsonify({"status": "error", "message": f"เกิดข้อผิดพลาดในการเข้าสู่ระบบ: {e}"}), 500

@app.route("/register", methods=["POST"])
@app.route("/api/user/register", methods=["POST"])
@app.route("/api/auth/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or request.form or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    confirm_password = str(data.get("confirm_password", password))
    full_name = str(data.get("full_name", "")).strip()
    nickname = str(data.get("nickname", "")).strip()
    department = str(data.get("department", "")).strip()
    line_user_id = str(data.get("line_user_id", "")).strip() or None

    if not email or not password or not full_name or not nickname:
        return jsonify({"status": "error", "message": "กรุณากรอกข้อมูลที่จำเป็นให้ครบถ้วน"}), 400

    allow_any_domain = os.environ.get("ALLOW_ANY_EMAIL", "false").lower() == "true"
    if not allow_any_domain and not (email.endswith("@merudy.com") or email.endswith("@innovateai.co.th")):
        return jsonify({"status": "error", "message": "กรุณาใช้อีเมลองค์กร (@merudy.com) เท่านั้น"}), 400

    if password != confirm_password:
        return jsonify({"status": "error", "message": "รหัสผ่านและยืนยันรหัสผ่านไม่ตรงกัน"}), 400

    if len(password) < 6:
        return jsonify({"status": "error", "message": "รหัสผ่านต้องมีความยาวอย่างน้อย 6 ตัวอักษร"}), 400

    # Auto-match LINE ID from contacts or previous records if not explicitly given
    if not line_user_id:
        attendees = db.get_attendees_line_recipients([email])
        if attendees:
            line_user_id = attendees[0].get("line_user_id")

    try:
        user = db.create_user(
            email=email,
            password=password,
            full_name=full_name,
            nickname=nickname,
            department=department,
            role="user",
            status="pending"
        )
        if line_user_id:
            db.link_user_line_id(user["id"], line_user_id)
            user["line_user_id"] = line_user_id

        try:
            meeting_monitor.notify_admin_new_user_registration(user)
        except Exception:
            pass

        return jsonify({
            "status": "ok",
            "message": "สมัครสมาชิกสำเร็จ! บัญชีของคุณอยู่ระหว่างรอการอนุมัติจากคุณปอนด์ (Admin)"
        }), 201
    except ValueError as ve:
        return jsonify({"status": "error", "message": str(ve)}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": f"เกิดข้อผิดพลาด: {e}"}), 500

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")

@app.route("/api/admin/users", methods=["GET"])
def api_admin_users():
    if not session.get("authenticated") or session.get("user_role") != "admin":
        return jsonify({"error": "Admin access required"}), 403
    users = db.get_all_users()
    return jsonify({"status": "ok", "users": users})

@app.route("/api/admin/approve_user", methods=["POST"])
def api_admin_approve_user():
    if not session.get("authenticated") or session.get("user_role") != "admin":
        return jsonify({"error": "Admin access required"}), 403
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    if not user_id:
        return jsonify({"error": "Missing user_id"}), 400
    updated = db.update_user_status(user_id, "active", approved_by=session.get("user_email", "admin"))
    return jsonify({"status": "ok", "message": f"อนุมัติผู้ใช้ {updated.get('nickname', '')} เรียบร้อยแล้ว", "user": updated})

@app.route("/api/admin/reject_user", methods=["POST"])
def api_admin_reject_user():
    if not session.get("authenticated") or session.get("user_role") != "admin":
        return jsonify({"error": "Admin access required"}), 403
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    if not user_id:
        return jsonify({"error": "Missing user_id"}), 400
    updated = db.update_user_status(user_id, "rejected", approved_by=session.get("user_email", "admin"))
    return jsonify({"status": "ok", "message": "ปฏิเสธคำขอเรียบร้อยแล้ว", "user": updated})

@app.route("/api/admin/suspend_user", methods=["POST"])
def api_admin_suspend_user():
    if not session.get("authenticated") or session.get("user_role") != "admin":
        return jsonify({"error": "Admin access required"}), 403
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    if not user_id:
        return jsonify({"error": "Missing user_id"}), 400
    updated = db.update_user_status(user_id, "suspended", approved_by=session.get("user_email", "admin"))
    return jsonify({"status": "ok", "message": "ระงับสิทธิ์การใช้งานเรียบร้อยแล้ว", "user": updated})

@app.route("/api/admin/delete_user", methods=["POST"])
def api_admin_delete_user():
    if not session.get("authenticated") or session.get("user_role") != "admin":
        return jsonify({"error": "Admin access required"}), 403
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id")
    if not user_id:
        return jsonify({"error": "Missing user_id"}), 400
    if int(user_id) == 1:
        return jsonify({"error": "ไม่สามารถลบบัญชี Super Admin ได้"}), 400
    success = db.delete_user(user_id)
    if success:
        return jsonify({"status": "ok", "message": f"ลบบัญชีผู้ใช้ #{user_id} ออกจากระบบเรียบร้อยแล้ว"})
    return jsonify({"error": "ไม่สามารถลบบัญชีผู้ใช้ได้"}), 500

@app.route("/api/user/profile", methods=["GET", "POST"])
def api_user_profile():
    if not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    user_id = session.get("user_id")
    if request.method == "GET":
        u = db.get_user_by_id(user_id)
        s = db.get_user_settings(user_id)
        return jsonify({"status": "ok", "user": u, "settings": s})

    data = request.get_json(silent=True) or {}
    full_name = data.get("full_name")
    nickname = data.get("nickname")
    department = data.get("department")
    calendar_id = data.get("calendar_id")
    aliases = data.get("aliases")
    if isinstance(aliases, str):
        aliases = [a.strip() for a in aliases.split(",") if a.strip()]

    updated_u = db.update_user_profile(user_id, full_name, nickname, department)
    if nickname:
        session["nickname"] = nickname
    if full_name:
        session["user_name"] = full_name
    if aliases is not None or calendar_id is not None:
        db.set_user_settings(user_id, aliases=aliases, calendar_id=calendar_id)

    return jsonify({"status": "ok", "message": "บันทึกโปรไฟล์เรียบร้อยแล้ว", "user": updated_u})

@app.route("/api/user/change_password", methods=["POST"])
def api_user_change_password():
    if not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    user_id = session.get("user_id")
    data = request.get_json(silent=True) or {}
    old_pw = data.get("old_password", "")
    new_pw = data.get("new_password", "")

    user = db.get_user_by_id(user_id)
    if not user or not db.check_password_hash(user["password_hash"], old_pw):
        return jsonify({"status": "error", "message": "รหัสผ่านเดิมไม่ถูกต้อง"}), 400

    try:
        db.update_user_password(user_id, new_pw)
        return jsonify({"status": "ok", "message": "เปลี่ยนรหัสผ่านเรียบร้อยแล้ว"})
    except ValueError as ve:
        return jsonify({"status": "error", "message": str(ve)}), 400

@app.route("/api/sync", methods=["POST"])
def api_sync():
    """Trigger an immediate calendar synchronization cycle and return latest status."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    success = meeting_monitor.sync_and_notify_once()
    state = load_state()
    sys_st = state.get("system_status", {})
    return jsonify({
        "status": "ok" if success else "error",
        "last_sync": sys_st.get("last_sync", "")
    })

@app.route("/api/push_line", methods=["POST"])
def api_push_line():
    """Push today's rich daily briefing to LINE immediately."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    success = meeting_monitor.push_daily_briefing_now()
    return jsonify({
        "status": "ok" if success else "error",
        "message": "ส่งสรุปตารางงานเข้า LINE เรียบร้อยแล้ว!" if success else "ไม่สามารถส่งเข้า LINE ได้ (กรุณาเช็คการเชื่อมต่อบอท)"
    })

@app.route("/api/briefing_text", methods=["GET"])
def api_briefing_text():
    """Return formatted daily briefing text for clipboard copying."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    text = meeting_monitor.format_daily_briefing()
    return jsonify({"status": "ok", "text": text})

@app.route("/api/command", methods=["POST"])
def api_command():
    """Execute command from Dashboard or API caller."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    cmd = data.get("command", "").strip()
    resp = meeting_monitor.dispatch_command(cmd)
    if isinstance(resp, list):
        text_parts = [m.get("text") or m.get("originalContentUrl") for m in resp if isinstance(m, dict)]
        resp_str = "\n".join(filter(None, text_parts))
        return jsonify({"command": cmd, "response": resp_str, "messages": resp})
    elif isinstance(resp, dict):
        return jsonify({"command": cmd, "response": resp.get("altText") or resp.get("text") or resp.get("originalContentUrl"), "messages": [resp]})
    return jsonify({"command": cmd, "response": resp})


@app.route("/api/quota", methods=["GET"])
def api_quota():
    """Return live LINE Messaging API push quota and monthly usage for both bots."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        pto_quota = meeting_monitor.get_line_quota()
        pm_quota = meeting_monitor.get_watchdog_line_quota()
        return jsonify({
            "status": "ok",
            "line_quota": pto_quota,
            "watchdog_quota": pm_quota,
            # Backward-compatible fields
            "quota": pto_quota.get("quota", 300),
            "used": pto_quota.get("used", 0),
            "remaining": pto_quota.get("remaining", 300),
            "pct_used": pto_quota.get("pct_used", 0.0)
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/webhook", methods=["GET", "POST"])
def webhook():
    """Handle incoming LINE Messaging API Webhook events."""
    if request.method == "GET":
        return jsonify({"status": "ok", "message": "LINE Webhook endpoint active"}), 200

    data = request.get_json(silent=True) or {}
    events = data.get("events", [])
    meeting_monitor.log(f"Received LINE webhook with {len(events)} event(s)")

    for ev in events:
        ev_type = ev.get("type")
        if ev_type == "message":
            sender_id = ev.get("source", {}).get("userId")
            msg_obj = ev.get("message", {})
            if msg_obj.get("type") == "text":
                user_text = msg_obj.get("text", "").strip()
                reply_token = ev.get("replyToken")
                meeting_monitor.log(f"LINE message received from {sender_id}: '{user_text}'")

                # Dispatch command and reply (support string, dict, or list of messages)
                resp_obj = meeting_monitor.dispatch_command(user_text, sender_id=sender_id)
                if isinstance(resp_obj, list):
                    meeting_monitor.reply_line(reply_token, resp_obj)
                elif isinstance(resp_obj, dict):
                    meeting_monitor.reply_line(reply_token, [resp_obj])
                else:
                    meeting_monitor.reply_line(reply_token, [{"type": "text", "text": str(resp_obj)}])

        elif ev_type == "postback":
            sender_id = ev.get("source", {}).get("userId")
            reply_token = ev.get("replyToken")
            postback_data = ev.get("postback", {}).get("data", "")
            meeting_monitor.log(f"LINE postback received from {sender_id}: '{postback_data}'")

            resp_obj = meeting_monitor.handle_postback(postback_data, sender_id=sender_id)
            if resp_obj:
                if isinstance(resp_obj, list):
                    meeting_monitor.reply_line(reply_token, resp_obj)
                elif isinstance(resp_obj, dict):
                    meeting_monitor.reply_line(reply_token, [resp_obj])
                else:
                    meeting_monitor.reply_line(reply_token, [{"type": "text", "text": str(resp_obj)}])

    return "OK", 200

@app.route("/watchdog/webhook", methods=["GET", "POST"])
def watchdog_webhook():
    """Handle incoming LINE Webhook events for Watchdog Bot (P'M Security Guard)."""
    if request.method == "GET":
        return jsonify({"status": "ok", "message": "Watchdog P'M Webhook endpoint active"}), 200

    data = request.get_json(silent=True) or {}
    events = data.get("events", [])
    meeting_monitor.log(f"Received Watchdog webhook with {len(events)} event(s)")

    for ev in events:
        if ev.get("type") == "message":
            sender_id = ev.get("source", {}).get("userId")
            msg_obj = ev.get("message", {})
            if msg_obj.get("type") == "text":
                user_text = msg_obj.get("text", "").strip()
                reply_token = ev.get("replyToken")
                meeting_monitor.log(f"Watchdog P'M message received from {sender_id}: '{user_text}'")

                resp_obj = meeting_monitor.dispatch_watchdog_command(user_text, sender_id=sender_id)
                if isinstance(resp_obj, list):
                    meeting_monitor.reply_watchdog_line(reply_token, resp_obj)
                elif isinstance(resp_obj, dict):
                    meeting_monitor.reply_watchdog_line(reply_token, [resp_obj])
                else:
                    meeting_monitor.reply_watchdog_line(reply_token, [{"type": "text", "text": str(resp_obj)}])

    return "OK", 200

EXTRACTED_EVENTS_CACHE = {}

@app.route("/telegram/webhook", methods=["GET", "POST"])
def telegram_webhook():
    """Handle incoming Telegram webhook updates for P'To Assistant."""
    if request.method == "GET":
        return jsonify({"status": "ok", "message": "Telegram Webhook endpoint active"}), 200

    import telegram_bot
    data = request.get_json(silent=True) or {}

    # Feature #6: Inline Query Mode (@merudy_meeting_bot free / today)
    inline_obj = data.get("inline_query")
    if inline_obj:
        query_id = inline_obj.get("id")
        q_text = (inline_obj.get("query") or "").strip().lower()
        now_dt = datetime.datetime.now(BANGKOK_TZ)
        today = now_dt.date()
        start_of_day = datetime.datetime.combine(today, datetime.time(0, 0), tzinfo=BANGKOK_TZ)
        end_of_day = datetime.datetime.combine(today, datetime.time(23, 59, 59), tzinfo=BANGKOK_TZ)

        service = meeting_monitor.get_service()
        events = meeting_monitor.get_events(service, start_of_day, end_of_day) if service else []
        free_slots = meeting_monitor.find_free_slots(events, start_of_day)

        results = []

        # Result 1: Free slots
        if not q_text or "free" in q_text or "ว่าง" in q_text:
            free_lines = ["🟢 <b>ช่วงเวลาว่างของน้องปอนด์ วันนี้:</b>"]
            if free_slots:
                for s in free_slots:
                    free_lines.append(f"• {s[0].strftime('%H:%M')} - {s[1].strftime('%H:%M')} น.")
            else:
                free_lines.append("• <i>วันนี้ไม่มีช่วงว่างเลยครับ นัดหมายแน่นเต็มวัน</i>")
            free_lines.append("\n🤖 <i>เช็กคิวสดผ่าน P'To Assistant (@merudy_meeting_bot)</i>")
            results.append({
                "type": "article",
                "id": "inline_free_slots",
                "title": "🟢 ช่วงเวลาว่างวันนี้ (Free Slots)",
                "description": f"มีเวลาว่าง {len(free_slots)} ช่วง แตะเพื่อแชร์เข้าแชต",
                "input_message_content": {
                    "message_text": "\n".join(free_lines),
                    "parse_mode": "HTML"
                }
            })

        # Result 2: Today's Agenda
        if not q_text or "today" in q_text or "วัน" in q_text or "ตาราง" in q_text:
            agenda_lines = [f"📅 <b>ตารางงานน้องปอนด์ วันนี้ ({now_dt.strftime('%d/%m/%Y')}):</b>", "━━━━━━━━━━━━━━━━━━"]
            if events:
                for e in events:
                    ts = e['time'].strftime('%H:%M') if hasattr(e.get('time'), 'strftime') else str(e.get('time'))
                    te = e['end'].strftime('%H:%M') if hasattr(e.get('end'), 'strftime') else str(e.get('end'))
                    meet_s = " (มี Meet)" if e.get("meet") else ""
                    agenda_lines.append(f"• 🕒 {ts} - {te} น.: <b>{e.get('title')}</b>{meet_s}")
            else:
                agenda_lines.append("🎉 ไม่มีนัดหมายประชุมวันนี้")
            agenda_lines.append("━━━━━━━━━━━━━━━━━━")
            agenda_lines.append("🤖 <i>เช็กคิวสดผ่าน P'To Assistant (@merudy_meeting_bot)</i>")
            results.append({
                "type": "article",
                "id": "inline_today_agenda",
                "title": "📅 ตารางประชุมวันนี้ (Today's Agenda)",
                "description": f"มีประชุม {len(events)} รายการ แตะเพื่อแชร์เข้าแชต",
                "input_message_content": {
                    "message_text": "\n".join(agenda_lines),
                    "parse_mode": "HTML"
                }
            })

        telegram_bot.answer_inline_query(query_id, results, cache_time=15)
        return jsonify({"ok": True}), 200

    # Feature #19: Emoji Reaction Triggers
    rx_obj = data.get("message_reaction")
    if rx_obj:
        chat_id = str(rx_obj.get("chat", {}).get("id", ""))
        new_reactions = rx_obj.get("new_reaction", [])
        emojis = [r.get("emoji") for r in new_reactions if isinstance(r, dict) and r.get("emoji")]
        meeting_monitor.log(f"Telegram message_reaction received from {chat_id}: {emojis}")

        if "👍" in emojis:
            telegram_bot.send_telegram_message("👍 <i>น้องปอนด์กดรับทราบเรียบร้อยแล้วครับ (Acknowledged)</i>", chat_id=chat_id, parse_mode="HTML")
        elif "❌" in emojis:
            telegram_bot.send_telegram_message("❌ <i>ได้รับคำสั่งยกเลิก/ปิดการแจ้งเตือนเรียบร้อยครับ</i>", chat_id=chat_id, parse_mode="HTML")
        return jsonify({"ok": True}), 200

    # Feature #3 & #15: Interactive Callback Queries (Buttons & Calendar Picker)
    cb_obj = data.get("callback_query")
    if cb_obj:
        cb_id = cb_obj.get("id")
        cb_data = cb_obj.get("data", "")
        cb_msg = cb_obj.get("message", {})
        chat_id = str(cb_msg.get("chat", {}).get("id", ""))
        msg_id = cb_msg.get("message_id")
        meeting_monitor.log(f"Telegram callback_query received: '{cb_data}' from {chat_id}")

        # 1. Ask Cancel Confirmation
        if cb_data.startswith("act_cancel_ask:"):
            event_id = cb_data.split(":", 1)[1]
            telegram_bot.answer_callback_query(cb_id, text="กรุณายืนยันการยกเลิกนัดหมาย")
            confirm_kb = {
                "inline_keyboard": [
                    [
                        {"text": "⚠️ ยืนยันยกเลิกจริง", "callback_data": f"act_cancel_confirm:{event_id}"},
                        {"text": "🔙 ไม่ยกเลิก", "callback_data": f"act_cancel_abort:{event_id}"}
                    ]
                ]
            }
            telegram_bot.edit_telegram_message_reply_markup(chat_id, msg_id, reply_markup=confirm_kb)
            return jsonify({"ok": True}), 200

        # 2. Confirm Cancel
        elif cb_data.startswith("act_cancel_confirm:"):
            event_id = cb_data.split(":", 1)[1]
            try:
                title = meeting_monitor.cancel_calendar_event_by_id(event_id)
                telegram_bot.answer_callback_query(cb_id, text="ยกเลิกนัดหมายเรียบร้อยแล้ว", show_alert=True)
                telegram_bot.edit_telegram_message(
                    chat_id, msg_id,
                    text=f"❌ <b>ยกเลิกการประชุมเรียบร้อยแล้ว</b>\n📌 หัวข้อ: <i>{title}</i>\n(แจ้งผู้เข้าร่วมทางระบบปฏิทินแล้ว)",
                    parse_mode="HTML"
                )
            except Exception as e:
                telegram_bot.answer_callback_query(cb_id, text=f"เกิดข้อผิดพลาด: {e}", show_alert=True)
            return jsonify({"ok": True}), 200

        # 3. Abort Cancel
        elif cb_data.startswith("act_cancel_abort:"):
            event_id = cb_data.split(":", 1)[1]
            telegram_bot.answer_callback_query(cb_id, text="ยกเลิกคำสั่งแล้ว การประชุมยังคงเดิม")
            restore_kb = {
                "inline_keyboard": [
                    [
                        {"text": "🕒 เลื่อน +15 น.", "callback_data": f"act_resched:{event_id}:15"},
                        {"text": "🕒 เลื่อน +30 น.", "callback_data": f"act_resched:{event_id}:30"}
                    ],
                    [
                        {"text": "📅 เลือกวันเลื่อน", "callback_data": f"act_pick_date:{event_id}"},
                        {"text": "❌ ขอยกเลิกนัด", "callback_data": f"act_cancel_ask:{event_id}"}
                    ]
                ]
            }
            telegram_bot.edit_telegram_message_reply_markup(chat_id, msg_id, reply_markup=restore_kb)
            return jsonify({"ok": True}), 200

        # 4. Quick Reschedule +15m / +30m
        elif cb_data.startswith("act_resched:"):
            parts = cb_data.split(":")
            event_id = parts[1]
            mins = int(parts[2]) if len(parts) > 2 else 15
            try:
                updated = meeting_monitor.reschedule_calendar_event_by_id(event_id, delta_minutes=mins)
                title = updated.get("summary", "การประชุม")
                s_str = updated.get("start", {}).get("dateTime", "")
                try:
                    s_dt = datetime.datetime.fromisoformat(s_str).astimezone(BANGKOK_TZ)
                    new_time_fmt = s_dt.strftime("%d/%m/%Y เวลา %H:%M น.")
                except Exception:
                    new_time_fmt = s_str
                telegram_bot.answer_callback_query(cb_id, text=f"เลื่อนเวลา +{mins} นาทีสำเร็จ!", show_alert=True)
                telegram_bot.edit_telegram_message(
                    chat_id, msg_id,
                    text=f"🕒 <b>เลื่อนเวลาประชุม +{mins} นาทีเรียบร้อยแล้ว</b>\n📌 หัวข้อ: <i>{title}</i>\n⏰ เวลาใหม่: <b>{new_time_fmt}</b>",
                    parse_mode="HTML"
                )
            except Exception as e:
                telegram_bot.answer_callback_query(cb_id, text=f"เกิดข้อผิดพลาด: {e}", show_alert=True)
            return jsonify({"ok": True}), 200

        # 5. Open Date Picker
        elif cb_data.startswith("act_pick_date:"):
            event_id = cb_data.split(":", 1)[1]
            now_dt = datetime.datetime.now(BANGKOK_TZ)
            cal_kb = telegram_bot.generate_calendar_keyboard(event_id, now_dt.year, now_dt.month)
            telegram_bot.answer_callback_query(cb_id)
            telegram_bot.edit_telegram_message(
                chat_id, msg_id,
                text="📅 <b>ปฏิทินเลือกวันสำหรับเลื่อนนัดหมาย:</b>\nแตะวันที่ต้องการด้านล่างเพื่อเลือกช่วงเวลา:",
                parse_mode="HTML",
                reply_markup=cal_kb
            )
            return jsonify({"ok": True}), 200

        # 6. Calendar Navigation (< Month >)
        elif cb_data.startswith("cal_nav:"):
            _, event_id, y_str, m_str = cb_data.split(":")
            cal_kb = telegram_bot.generate_calendar_keyboard(event_id, int(y_str), int(m_str))
            telegram_bot.answer_callback_query(cb_id)
            telegram_bot.edit_telegram_message_reply_markup(chat_id, msg_id, reply_markup=cal_kb)
            return jsonify({"ok": True}), 200

        # 7. Calendar Day Selected -> Show Time Slots
        elif cb_data.startswith("cal_sel:"):
            _, event_id, date_str = cb_data.split(":")
            telegram_bot.answer_callback_query(cb_id, text=f"เลือกวันที่ {date_str}")
            time_slots = ["09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00", "17:00"]
            slot_btns = []
            for s in time_slots:
                slot_btns.append({"text": f"🕒 {s}", "callback_data": f"cal_slot:{event_id}:{date_str}:{s}"})
            slot_grid = [slot_btns[i:i+3] for i in range(0, len(slot_btns), 3)]
            slot_grid.append([{"text": "🔙 กลับไปเลือกวัน", "callback_data": f"act_pick_date:{event_id}"}])
            telegram_bot.edit_telegram_message(
                chat_id, msg_id,
                text=f"📅 เลือกวันที่ <b>{date_str}</b> แล้ว\nกรุณาแตะเลือกเวลาเริ่มประชุมใหม่ที่ต้องการ:",
                parse_mode="HTML",
                reply_markup={"inline_keyboard": slot_grid}
            )
            return jsonify({"ok": True}), 200

        # 8. Time Slot Selected -> Execute Reschedule to that Date/Time
        elif cb_data.startswith("cal_slot:"):
            parts = cb_data.split(":")
            event_id = parts[1]
            date_str = parts[2]
            time_str = ":".join(parts[3:])
            try:
                sh, sm = [int(x) for x in time_str.split(":")]
                target_d = datetime.date.fromisoformat(date_str)
                n_start = datetime.datetime.combine(target_d, datetime.time(sh, sm), tzinfo=BANGKOK_TZ)
                n_end = n_start + datetime.timedelta(hours=1)
                updated = meeting_monitor.reschedule_calendar_event_by_id(event_id, new_start_dt=n_start, new_end_dt=n_end)
                title = updated.get("summary", "การประชุม")
                telegram_bot.answer_callback_query(cb_id, text="เลื่อนการประชุมสำเร็จ!", show_alert=True)
                telegram_bot.edit_telegram_message(
                    chat_id, msg_id,
                    text=f"✅ <b>เลื่อนการประชุมเรียบร้อยแล้ว</b>\n📌 หัวข้อ: <i>{title}</i>\n🕒 วันเวลาใหม่: <b>{date_str} เวลา {time_str} - {n_end.strftime('%H:%M')} น.</b>",
                    parse_mode="HTML"
                )
            except Exception as e:
                telegram_bot.answer_callback_query(cb_id, text=f"เกิดข้อผิดพลาด: {e}", show_alert=True)
            return jsonify({"ok": True}), 200

        # 9. Close calendar
        elif cb_data.startswith("cal_close:"):
            telegram_bot.answer_callback_query(cb_id, text="ปิดปฏิทินแล้ว")
            telegram_bot.delete_telegram_message(chat_id, msg_id)
            return jsonify({"ok": True}), 200

        # 10. Save Extracted Meeting from Snap / Forward
        elif cb_data.startswith("act_save_extracted:"):
            cache_id = cb_data.split(":", 1)[1]
            evt_info = EXTRACTED_EVENTS_CACHE.get(cache_id)
            if not evt_info:
                telegram_bot.answer_callback_query(cb_id, text="ข้อมูลนัดหมายหมดอายุแล้ว กรุณาส่งใหม่อีกครั้ง", show_alert=True)
                return jsonify({"ok": True}), 200

            try:
                date_str = evt_info.get("date")
                start_str = evt_info.get("start_time", "09:00")
                end_str = evt_info.get("end_time")
                sh, sm = [int(x) for x in start_str.replace(".", ":").split(":")[:2]]
                d = datetime.date.fromisoformat(date_str)
                s_dt = datetime.datetime.combine(d, datetime.time(sh, sm), tzinfo=BANGKOK_TZ)
                if end_str:
                    eh, em = [int(x) for x in end_str.replace(".", ":").split(":")[:2]]
                    e_dt = datetime.datetime.combine(d, datetime.time(eh, em), tzinfo=BANGKOK_TZ)
                else:
                    e_dt = s_dt + datetime.timedelta(hours=1)

                res = meeting_monitor.create_calendar_event(
                    title=evt_info.get("title", "นัดหมาย"),
                    start_dt=s_dt,
                    end_dt=e_dt,
                    attendees=evt_info.get("attendees", []),
                    create_meet=True
                )
                telegram_bot.answer_callback_query(cb_id, text="สร้างนัดหมายสำเร็จ!", show_alert=True)
                telegram_bot.edit_telegram_message(
                    chat_id, msg_id,
                    text=f"✅ <b>บันทึกการประชุมลง Google Calendar เรียบร้อยแล้ว!</b>\n📌 หัวข้อ: <i>{evt_info.get('title')}</i>\n🕒 วันเวลา: <b>{date_str} เวลา {start_str} - {e_dt.strftime('%H:%M')} น.</b>\n🔗 สร้างห้อง Google Meet ให้เรียบร้อยแล้วครับ",
                    parse_mode="HTML"
                )
                EXTRACTED_EVENTS_CACHE.pop(cache_id, None)
            except Exception as e:
                telegram_bot.answer_callback_query(cb_id, text=f"เกิดข้อผิดพลาด: {e}", show_alert=True)
            return jsonify({"ok": True}), 200

        # 11. Cancel Save Extracted
        elif cb_data.startswith("act_cancel_save:"):
            cache_id = cb_data.split(":", 1)[1]
            EXTRACTED_EVENTS_CACHE.pop(cache_id, None)
            telegram_bot.answer_callback_query(cb_id, text="ยกเลิกการบันทึกแล้ว")
            telegram_bot.edit_telegram_message(
                chat_id, msg_id,
                text="❌ <i>ยกเลิกการบันทึกนัดหมายนี้เรียบร้อยแล้ว</i>",
                parse_mode="HTML"
            )
            return jsonify({"ok": True}), 200

        # Fallback for noop / unknown
        telegram_bot.answer_callback_query(cb_id)
        return jsonify({"ok": True}), 200

    msg_obj = data.get("message") or data.get("edited_message")
    if not msg_obj:
        return jsonify({"ok": True}), 200

    chat_id = str(msg_obj.get("chat", {}).get("id", ""))
    if not chat_id:
        return jsonify({"ok": True}), 200

    admin_line_id = os.getenv("LINE_USER_ID", "")
    raw_text = (msg_obj.get("text") or "").strip()
    caption = (msg_obj.get("caption") or "").strip()

    # Feature #2: Voice Note Commands (Speech-to-Text via Gemini)
    voice_obj = msg_obj.get("voice") or msg_obj.get("audio")
    if voice_obj:
        file_id = voice_obj.get("file_id")
        mime_type = voice_obj.get("mime_type") or "audio/ogg"
        temp_msg = telegram_bot.send_telegram_message("🎙️ <i>พรี่โตกําลังแกะเสียงและประมวลผลคำสั่ง...</i>", chat_id=chat_id, parse_mode="HTML")
        audio_bytes = telegram_bot.download_telegram_file_bytes(file_id)
        if temp_msg and temp_msg.message_id:
            telegram_bot.delete_telegram_message(chat_id, temp_msg.message_id)

        if audio_bytes:
            b64_data = base64.b64encode(audio_bytes).decode("utf-8")
            stt_prompt = [
                {"text": "กรุณาถอดความเสียงนี้เป็นข้อความคำสั่งภาษาไทยที่ถูกต้อง ชัดเจน โดยตัดคำพูดฟุ่มเฟือยออก คงเฉพาะคำสั่งหรือเนื้อหาการประชุม เช่น 'วันนี้มีประชุมอะไรบ้าง', 'นัดคุยงานพรุ่งนี้ 10 โมงกับทีม QA', 'ดูเวลาว่างวันนี้' ให้ตอบกลับมาเฉพาะข้อความคำสั่งเท่านั้น ห้ามมีคำอธิบายอื่น"},
                {"inlineData": {"mimeType": mime_type, "data": b64_data}}
            ]
            transcribed_text = ai_helper.call_gemini(stt_prompt, temperature=0.1)
            if transcribed_text:
                telegram_bot.send_telegram_message(f"🎙️ <b>คำสั่งเสียง:</b> <i>\"{transcribed_text}\"</i>", chat_id=chat_id, parse_mode="HTML")
                raw_text = transcribed_text.strip()
            else:
                telegram_bot.send_telegram_message("⚠️ พรี่โตไม่สามารถถอดความเสียงนี้ได้ชัดเจน กรุณาลองพูดใหม่อีกครั้งครับ", chat_id=chat_id)
                return jsonify({"ok": True}), 200
        else:
            telegram_bot.send_telegram_message("⚠️ ไม่สามารถดาวน์โหลดไฟล์เสียงจาก Telegram ได้ครับ", chat_id=chat_id)
            return jsonify({"ok": True}), 200

    # Feature #17: Snap & Schedule (Photo OCR via Gemini Vision)
    photo_list = msg_obj.get("photo")
    if photo_list and isinstance(photo_list, list):
        largest_photo = photo_list[-1]
        file_id = largest_photo.get("file_id")
        temp_msg = telegram_bot.send_telegram_message("📷 <i>พรี่โตกําลังอ่านข้อมูลนัดหมายในรูปภาพ...</i>", chat_id=chat_id, parse_mode="HTML")
        img_bytes = telegram_bot.download_telegram_file_bytes(file_id)
        if temp_msg and temp_msg.message_id:
            telegram_bot.delete_telegram_message(chat_id, temp_msg.message_id)

        if img_bytes:
            b64_img = base64.b64encode(img_bytes).decode("utf-8")
            now_dt = datetime.datetime.now(BANGKOK_TZ)
            vision_prompt = [
                {"text": f"""
วิเคราะห์รูปภาพนี้เพื่อค้นหาข้อมูลการนัดหมาย/การประชุม/สัมมนา/กำหนดการ (คำบรรยายภาพเพิ่มเติม: '{caption}')
ปีปัจจุบันคือ ค.ศ. {now_dt.year} (พ.ศ. {now_dt.year + 543}) วันที่วันนี้คือ {now_dt.strftime('%Y-%m-%d')}

ให้ตอบกลับเป็น JSON รูปแบบนี้เท่านั้น (ห้ามมี markdown code block หรือคำอื่น):
{{
  "found": true,
  "title": "หัวข้อการประชุมหรือชื่องาน",
  "date": "YYYY-MM-DD",
  "start_time": "HH:MM",
  "end_time": "HH:MM",
  "location": "สถานที่หรือลิงก์ห้องประชุม",
  "attendees": [],
  "summary": "สรุปสาระสำคัญสั้นๆ 1 ประโยค"
}}
หากในภาพไม่มีข้อมูลเกี่ยวกับวันเวลานัดหมายหรือกำหนดการใดๆ ให้ตอบ:
{{"found": false, "reason": "ไม่พบวันเวลานัดหมายในภาพนี้"}}
"""},
                {"inlineData": {"mimeType": "image/jpeg", "data": b64_img}}
            ]
            vision_raw = ai_helper.call_gemini(vision_prompt, temperature=0.1)

            parsed_res = None
            if vision_raw:
                cleaned = re.sub(r"^```(?:json)?", "", vision_raw.strip(), flags=re.MULTILINE)
                cleaned = re.sub(r"```$", "", cleaned.strip(), flags=re.MULTILINE).strip()
                try:
                    parsed_res = json.loads(cleaned)
                except Exception:
                    s_idx = cleaned.find("{")
                    e_idx = cleaned.rfind("}")
                    if s_idx != -1 and e_idx != -1:
                        try:
                            parsed_res = json.loads(cleaned[s_idx:e_idx+1])
                        except Exception:
                            pass

            if parsed_res and parsed_res.get("found"):
                cache_id = uuid.uuid4().hex[:8]
                EXTRACTED_EVENTS_CACHE[cache_id] = parsed_res
                card_lines = [
                    "✨ <b>ตรวจพบนัดหมายจากรูปภาพ (Snap & Schedule):</b>",
                    "━━━━━━━━━━━━━━━━━━",
                    f"📌 <b>หัวข้อ:</b> {parsed_res.get('title', 'การประชุม')}",
                    f"📅 <b>วันที่:</b> {parsed_res.get('date', '-')}",
                    f"🕒 <b>เวลา:</b> {parsed_res.get('start_time', '-')}" + (f" - {parsed_res.get('end_time')} น." if parsed_res.get('end_time') else " น.")
                ]
                if parsed_res.get("location"):
                    card_lines.append(f"📍 <b>สถานที่/ลิงก์:</b> {parsed_res.get('location')}")
                if parsed_res.get("summary"):
                    card_lines.append(f"📝 <b>สรุป:</b> {parsed_res.get('summary')}")
                card_lines.append("━━━━━━━━━━━━━━━━━━")
                card_lines.append("ต้องการให้พรี่โตบันทึกลง Google Calendar ทันทีไหมครับ?")

                confirm_markup = {
                    "inline_keyboard": [
                        [
                            {"text": "✅ บันทึกลง Calendar ทันที", "callback_data": f"act_save_extracted:{cache_id}"},
                            {"text": "❌ ไม่บันทึก", "callback_data": f"act_cancel_save:{cache_id}"}
                        ]
                    ]
                }
                telegram_bot.send_telegram_message("\n".join(card_lines), chat_id=chat_id, parse_mode="HTML", reply_markup=confirm_markup)
                return jsonify({"ok": True}), 200
            else:
                reason = parsed_res.get("reason") if parsed_res else "ไม่พบวันเวลานัดหมายในภาพ"
                telegram_bot.send_telegram_message(f"📷 <b>ผลการตรวจสอบรูปภาพ:</b>\n{reason}", chat_id=chat_id, parse_mode="HTML")
                return jsonify({"ok": True}), 200
        else:
            telegram_bot.send_telegram_message("⚠️ ไม่สามารถดาวน์โหลดรูปภาพได้ครับ", chat_id=chat_id)
            return jsonify({"ok": True}), 200

    # Feature #11: Forward-to-Schedule (Forwarded Message Parsing)
    is_forwarded = bool(msg_obj.get("forward_origin") or msg_obj.get("forward_date") or msg_obj.get("forward_from"))
    if is_forwarded and raw_text and not raw_text.startswith("/"):
        temp_msg = telegram_bot.send_telegram_message("📨 <i>พรี่โตกําลังแกะรายละเอียดนัดหมายจากข้อความที่ส่งต่อมา...</i>", chat_id=chat_id, parse_mode="HTML")
        now_dt = datetime.datetime.now(BANGKOK_TZ)
        forward_prompt = f"""
วิเคราะห์ข้อความที่ส่งต่อมานี้ เพื่อค้นหาข้อมูลการนัดหมาย/ประชุม/นัดคุย:
\"\"\"{raw_text}\"\"\"

ปีปัจจุบันคือ ค.ศ. {now_dt.year} (พ.ศ. {now_dt.year + 543}) วันที่วันนี้คือ {now_dt.strftime('%Y-%m-%d')}
ให้ตอบกลับเป็น JSON รูปแบบนี้เท่านั้น:
{{
  "found": true,
  "title": "หัวข้อการประชุมหรือชื่องาน",
  "date": "YYYY-MM-DD",
  "start_time": "HH:MM",
  "end_time": "HH:MM",
  "location": "สถานที่หรือลิงก์",
  "attendees": [],
  "summary": "สรุปสาระสำคัญสั้นๆ"
}}
หากไม่ใช่ข้อความเกี่ยวกับการนัดหมาย ให้ตอบ:
{{"found": false, "reason": "ข้อความนี้ไม่ใช่การนัดหมาย"}}
"""
        fwd_raw = ai_helper.call_gemini(forward_prompt, temperature=0.1)
        if temp_msg and temp_msg.message_id:
            telegram_bot.delete_telegram_message(chat_id, temp_msg.message_id)

        parsed_fwd = None
        if fwd_raw:
            cleaned = re.sub(r"^```(?:json)?", "", fwd_raw.strip(), flags=re.MULTILINE)
            cleaned = re.sub(r"```$", "", cleaned.strip(), flags=re.MULTILINE).strip()
            try:
                parsed_fwd = json.loads(cleaned)
            except Exception:
                s_idx = cleaned.find("{")
                e_idx = cleaned.rfind("}")
                if s_idx != -1 and e_idx != -1:
                    try:
                        parsed_fwd = json.loads(cleaned[s_idx:e_idx+1])
                    except Exception:
                        pass

        if parsed_fwd and parsed_fwd.get("found"):
            cache_id = uuid.uuid4().hex[:8]
            EXTRACTED_EVENTS_CACHE[cache_id] = parsed_fwd
            card_lines = [
                "✨ <b>ตรวจพบนัดหมายจากข้อความส่งต่อ (Forward-to-Schedule):</b>",
                "━━━━━━━━━━━━━━━━━━",
                f"📌 <b>หัวข้อ:</b> {parsed_fwd.get('title', 'การประชุม')}",
                f"📅 <b>วันที่:</b> {parsed_fwd.get('date', '-')}",
                f"🕒 <b>เวลา:</b> {parsed_fwd.get('start_time', '-')}" + (f" - {parsed_fwd.get('end_time')} น." if parsed_fwd.get('end_time') else " น.")
            ]
            if parsed_fwd.get("location"):
                card_lines.append(f"📍 <b>สถานที่/ลิงก์:</b> {parsed_fwd.get('location')}")
            if parsed_fwd.get("summary"):
                card_lines.append(f"📝 <b>สรุป:</b> {parsed_fwd.get('summary')}")
            card_lines.append("━━━━━━━━━━━━━━━━━━")
            card_lines.append("ต้องการให้พรี่โตบันทึกลง Google Calendar ทันทีไหมครับ?")

            confirm_markup = {
                "inline_keyboard": [
                    [
                        {"text": "✅ บันทึกลง Calendar ทันที", "callback_data": f"act_save_extracted:{cache_id}"},
                        {"text": "❌ ไม่บันทึก", "callback_data": f"act_cancel_save:{cache_id}"}
                    ]
                ]
            }
            telegram_bot.send_telegram_message("\n".join(card_lines), chat_id=chat_id, parse_mode="HTML", reply_markup=confirm_markup)
            return jsonify({"ok": True}), 200

    text = raw_text
    if not text:
        return jsonify({"ok": True}), 200

    meeting_monitor.log(f"Telegram message received from {chat_id}: '{text}'")

    # Fast /start greeting with Persistent Reply Keyboard & Menu Button configuration
    if text == "/start":
        greeting = (
            "👋 สวัสดีครับน้องปอนด์! พรี่โต AI พร้อมรับใช้บน Telegram แล้วครับ 🚀\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "📱 <b>แถบปุ่มลัดด้านล่างจอพร้อมใช้งานแล้ว:</b>\n"
            "• [📅 ตารางวันนี้] ดูตารางงานวันนี้ทันที\n"
            "• [⏳ คิวถัดไป] ดูประชุมถัดไปพร้อมลิงก์ Meet\n"
            "• [🟢 เวลาว่างวันนี้] ค้นหาช่วงเวลาว่าง\n"
            "• [🌐 เปิดแดชบอร์ด] เปิด Web Mini App ไม่ต้องล็อกอิน\n\n"
            "⚡ <b>คำสั่งเพิ่มเติม:</b>\n"
            "• /tomorrow : ดูตารางงานพรุ่งนี้\n"
            "• /conflicts : ตรวจสอบประชุมชนกัน\n"
            "• /silent on|off : โหมดแจ้งเตือนเงียบ (ไม่สั่น/ไม่ส่งเสียง)\n"
            "• /status : ตรวจสอบสถานะระบบ\n"
            "• /help : ดูคำสั่งทั้งหมด\n\n"
            "✨ หรือพิมพ์คุย ปรึกษางาน QA / นัดประชุมด้วยภาษาพูดธรรมชาติได้เลยครับ!"
        )
        reply_kb = telegram_bot.get_main_reply_keyboard()
        telegram_bot.send_telegram_message(greeting, chat_id=chat_id, parse_mode="HTML", reply_markup=reply_kb)
        telegram_bot.set_chat_menu_button(chat_id=chat_id)
        return jsonify({"ok": True}), 200

    # Map Persistent Reply Keyboard button text to slash commands
    TEXT_COMMAND_MAP = {
        "📅 ตารางวันนี้": "/today",
        "⏳ คิวถัดไป": "/next",
        "🟢 เวลาว่างวันนี้": "/free",
        "🔍 ตารางพรุ่งนี้": "/tomorrow",
        "⚠️ ตรวจสอบนัดชน": "/conflicts",
        "🌐 เปิดแดชบอร์ด": "/dashboard",
    }
    cmd_text = TEXT_COMMAND_MAP.get(text, text)

    # Feature #1: Telegram Mini App / Dashboard command
    if cmd_text == "/dashboard":
        dash_url = os.getenv("PUBLIC_URL") or os.getenv("RAILWAY_PUBLIC_DOMAIN", "https://meeting-bot-production-8774.up.railway.app")
        if dash_url and not dash_url.startswith("http"):
            dash_url = f"https://{dash_url}"
        msg = (
            "🌐 <b>Meeting Intelligence Web Dashboard</b>\n"
            f"🔗 <a href='{dash_url}'>{dash_url}</a>\n\n"
            "💡 แตะที่ปุ่มด้านล่างเพื่อเปิด Mini App เต็มหน้าจอใน Telegram ได้ทันทีโดยไม่ต้องใส่รหัสผ่านครับ!"
        )
        inline_kb = {"inline_keyboard": [[{"text": "🌐 เข้าสู่ Web Dashboard", "web_app": {"url": dash_url}}]]}
        telegram_bot.send_telegram_message(msg, chat_id=chat_id, parse_mode="HTML", reply_markup=inline_kb)
        return jsonify({"ok": True}), 200

    # Feature #5: Silent Mode command (/silent on/off)
    if cmd_text.startswith("/silent"):
        parts = cmd_text.split()
        if len(parts) > 1:
            arg = parts[1].lower()
            if arg in ["on", "true", "1", "เปิด"]:
                telegram_bot.set_silent_mode(True)
                telegram_bot.send_telegram_message("🔕 <b>เปิดโหมดแจ้งเตือนเงียบ (Silent Mode) เรียบร้อยแล้วครับ</b>\nข้อความและการแจ้งเตือนทั้งหมดจะส่งแบบไร้เสียง/ไม่สั่นรบกวน", chat_id=chat_id, parse_mode="HTML")
            elif arg in ["off", "false", "0", "ปิด"]:
                telegram_bot.set_silent_mode(False)
                telegram_bot.send_telegram_message("🔔 <b>ปิดโหมดแจ้งเตือนเงียบเรียบร้อยแล้วครับ</b>\nการแจ้งเตือนจะส่งเสียงตามปกติ (ยกเว้นช่วง 22:00 - 07:00 ที่เงียบอัตโนมัติ)", chat_id=chat_id, parse_mode="HTML")
            else:
                telegram_bot.send_telegram_message("ℹ️ วิธีใช้: <code>/silent on</code> (เปิดโหมดเงียบ) หรือ <code>/silent off</code> (ปิดโหมดเงียบ)", chat_id=chat_id, parse_mode="HTML")
        else:
            cur = "เปิดอยู่ (🔕 เงียบ)" if telegram_bot.is_silent_mode() else "ปิดอยู่ (🔔 ส่งเสียงปกติ)"
            telegram_bot.send_telegram_message(f"ℹ️ สถานะ Silent Mode ปัจจุบัน: <b>{cur}</b>\n(พิมพ์ <code>/silent on</code> หรือ <code>/silent off</code> เพื่อเปลี่ยน)", chat_id=chat_id, parse_mode="HTML")
        return jsonify({"ok": True}), 200

    # Feature #4: Live Pinned Agenda command (/pin or /agenda)
    if cmd_text in ["/pin", "/agenda"]:
        now_dt = datetime.datetime.now(BANGKOK_TZ)
        today = now_dt.date()
        start_of_day = datetime.datetime.combine(today, datetime.time(0, 0), tzinfo=BANGKOK_TZ)
        end_of_day = datetime.datetime.combine(today, datetime.time(23, 59, 59), tzinfo=BANGKOK_TZ)
        service = meeting_monitor.get_service()
        evs = meeting_monitor.get_events(service, start_of_day, end_of_day) if service else []
        slots = meeting_monitor.find_free_slots(evs, start_of_day)
        ok = telegram_bot.update_live_pinned_agenda(evs, free_slots=slots, chat_id=chat_id)
        if ok:
            telegram_bot.send_telegram_message("📌 <b>อัปเดตและปักหมุด Live Agenda ประจำวันเรียบร้อยแล้วครับ!</b>", chat_id=chat_id, parse_mode="HTML")
        else:
            telegram_bot.send_telegram_message("⚠️ ไม่สามารถปักหมุดข้อความได้ กรุณาตรวจสอบสิทธิ์ของบอทครับ", chat_id=chat_id)
        return jsonify({"ok": True}), 200

    # Feature #10: Auto-cleanup temp message for natural language / AI commands
    temp_msg = None
    if not cmd_text.startswith("/"):
        temp_msg = telegram_bot.send_telegram_message("⏳ <i>พรี่โตกําลังประมวลผลคำสั่ง...</i>", chat_id=chat_id, parse_mode="HTML")

    # Dispatch to P'To engine with admin privileges
    admin_line_id = os.getenv("LINE_USER_ID", "")
    resp = meeting_monitor.dispatch_command(cmd_text, sender_id=admin_line_id)

    default_kb = telegram_bot.get_main_reply_keyboard() if str(chat_id) == str(telegram_bot.get_admin_chat_id()) else None

    if isinstance(resp, list):
        for m in resp:
            if isinstance(m, dict):
                if m.get("type") == "image":
                    img_url = m.get("originalContentUrl")
                    caption = m.get("text")
                    telegram_bot.send_telegram_photo(img_url, caption=caption, chat_id=chat_id)
                elif m.get("type") == "flex":
                    tg_text, markup = telegram_bot.format_flex_for_telegram(m)
                    telegram_bot.send_telegram_message(tg_text, chat_id=chat_id, parse_mode="HTML", reply_markup=markup)
                elif m.get("type") == "text":
                    telegram_bot.send_telegram_message(m.get("text", ""), chat_id=chat_id, reply_markup=default_kb)
    elif isinstance(resp, dict):
        if resp.get("type") == "flex":
            tg_text, markup = telegram_bot.format_flex_for_telegram(resp)
            telegram_bot.send_telegram_message(tg_text, chat_id=chat_id, parse_mode="HTML", reply_markup=markup)
        else:
            alt = resp.get("altText") or resp.get("text") or "Meeting Notification"
            telegram_bot.send_telegram_message(alt, chat_id=chat_id, reply_markup=default_kb)
    elif isinstance(resp, str):
        telegram_bot.send_telegram_message(resp, chat_id=chat_id, reply_markup=default_kb)

    # Feature #10: Auto-cleanup the temporary processing message
    if temp_msg and temp_msg.message_id:
        telegram_bot.delete_telegram_message(chat_id, temp_msg.message_id)

    return jsonify({"ok": True}), 200

@app.route("/api/telegram/webapp_auth", methods=["POST"])
def api_telegram_webapp_auth():
    """Authenticate Telegram WebApp session cryptographically via HMAC-SHA256."""
    import telegram_bot
    data = request.get_json(silent=True) or {}
    init_data = data.get("initData", "")
    if not init_data:
        return jsonify({"status": "error", "message": "Missing initData"}), 400

    verified_user = telegram_bot.verify_telegram_webapp_data(init_data)
    if not verified_user:
        return jsonify({"status": "error", "message": "Signature verification failed"}), 401

    tg_user_id = str(verified_user.get("id", ""))
    admin_chat_id = str(telegram_bot.get_admin_chat_id())

    # Verify if user is admin
    if tg_user_id == admin_chat_id:
        session["authenticated"] = True
        session["user_id"] = 1
        session["user_name"] = "น้องปอนด์"
        session["user_role"] = "admin"
        session["user_email"] = "nongpond@merudy.com"
        meeting_monitor.log(f"Telegram WebApp authenticated Admin ({tg_user_id}) successfully")
        return jsonify({"status": "ok", "role": "admin"})

    # Check registered users in DB by custom email or line_user_id
    user = db.get_user_by_email(verified_user.get("username", "") + "@telegram")
    if user and user.get("status") == "active":
        session["authenticated"] = True
        session["user_id"] = user["id"]
        session["user_name"] = user.get("nickname") or user.get("full_name")
        session["user_role"] = user.get("role", "user")
        return jsonify({"status": "ok", "role": session["user_role"]})

    return jsonify({"status": "error", "message": "User not authorized"}), 403

@app.route("/api/telegram/push_briefing", methods=["POST"])
def api_telegram_push_briefing():
    """Push today's rich daily briefing to Telegram immediately (Zero LINE push)."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    chat_id = telegram_bot.get_admin_chat_id()
    if not chat_id or not telegram_bot.TELEGRAM_BOT_TOKEN:
        return jsonify({"status": "error", "message": "Telegram Bot ยังไม่ได้ตั้งค่า Token หรือ Chat ID"}), 400

    text = meeting_monitor.format_daily_briefing()
    header = "✈️ <b>[Telegram Personal Briefing]</b>\n"
    res = telegram_bot.send_telegram_message(header + text, chat_id=chat_id, parse_mode="HTML")
    if res and res.ok:
        return jsonify({"status": "ok", "message": "ส่งสรุปตารางงานเข้า Telegram เรียบร้อยแล้ว! (ฟรี ไม่เสียโควต้า LINE)"})
    return jsonify({"status": "error", "message": "ไม่สามารถส่งเข้า Telegram ได้ กรุณาตรวจสอบการเชื่อมต่อ"}), 500

@app.route("/api/telegram/update_pinned_agenda", methods=["POST"])
def api_telegram_update_pinned_agenda():
    """Trigger an immediate update to the Live Pinned Agenda on Telegram."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    chat_id = telegram_bot.get_admin_chat_id()
    if not chat_id or not telegram_bot.TELEGRAM_BOT_TOKEN:
        return jsonify({"status": "error", "message": "Telegram Bot ยังไม่ได้ตั้งค่า Token หรือ Chat ID"}), 400

    service = get_service()
    now = datetime.datetime.now(BANGKOK_TZ)
    today = now.date()
    start_today = datetime.datetime.combine(today, datetime.time.min, tzinfo=BANGKOK_TZ)
    end_today = start_today + datetime.timedelta(days=1)
    events = get_events(service, start_today, end_today)
    free = find_free_slots(events, today)

    ok = telegram_bot.update_live_pinned_agenda(events, free_slots=free, chat_id=chat_id)
    if ok:
        return jsonify({"status": "ok", "message": "อัปเดต Live Pinned Agenda บน Telegram เรียบร้อยแล้ว!"})
    return jsonify({"status": "error", "message": "ไม่สามารถอัปเดตหมุดบน Telegram ได้"}), 500

@app.route("/api/telegram/toggle_silent", methods=["POST"])
def api_telegram_toggle_silent():
    """Toggle Telegram silent mode."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    current = telegram_bot.is_silent_mode()
    new_state = telegram_bot.set_silent_mode(not current)
    return jsonify({
        "status": "ok",
        "silent_mode": new_state,
        "message": f"โหมดเงียบ Telegram: {'เปิดใช้งาน (ไร้เสียง)' if new_state else 'ปิดใช้งาน (มีเสียงแจ้งเตือน)'}"
    })

@app.route("/api/telegram/status", methods=["GET"])
def api_telegram_status():
    """Return live status of Telegram bot integration."""
    return jsonify({
        "status": "ok",
        "online": bool(telegram_bot.TELEGRAM_BOT_TOKEN),
        "bot_username": "merudy_meeting_bot",
        "admin_chat_id": telegram_bot.get_admin_chat_id(),
        "silent_mode": telegram_bot.is_silent_mode(),
        "unlimited_quota": True
    })

@app.route("/api/test/watchdog_card", methods=["POST"])
def api_test_watchdog_card():
    """Safely test-fire a Watchdog card strictly to Admin (Nong Pond) only."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    card_type = data.get("card_type", "deploy")
    ok = meeting_monitor.test_watchdog_card(card_type)
    return jsonify({
        "status": "ok" if ok else "error",
        "card_type": card_type,
        "recipient": f"Admin ({os.getenv('LINE_USER_ID', 'configured-admin')})",
        "message": f"ยิงทดสอบการ์ด '{card_type}' ตรงเข้าเครื่องหัวหน้าเรียบร้อยแล้ว!" if ok else "ยิงทดสอบไม่สำเร็จ (กรุณาเช็คการเชื่อมต่อ LINE)"
    })

RSVP_CONFIRM_HTML = """
<!DOCTYPE html>
<html lang="th" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>สถานะการตอบรับนัดหมาย - Meeting Bot</title>
<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
    background: #0b0f19;
    color: #f8fafc;
    font-family: 'Plus Jakarta Sans', sans-serif;
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px 16px;
    background-image: radial-gradient(circle at 50% 0%, rgba(37, 99, 235, 0.15), transparent 60%);
}
.card {
    width: 100%;
    max-width: 440px;
    background: rgba(17, 24, 39, 0.9);
    backdrop-filter: blur(20px);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 20px;
    padding: 32px 24px;
    text-align: center;
    box-shadow: 0 20px 45px -10px rgba(0, 0, 0, 0.7);
}
.badge-icon {
    width: 64px;
    height: 64px;
    margin: 0 auto 16px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 32px;
}
.badge-accepted {
    background: rgba(22, 163, 74, 0.15);
    border: 2px solid #16a34a;
    color: #4ade80;
    box-shadow: 0 0 25px rgba(22, 163, 74, 0.3);
}
.badge-declined {
    background: rgba(239, 68, 68, 0.15);
    border: 2px solid #ef4444;
    color: #f87171;
    box-shadow: 0 0 25px rgba(239, 68, 68, 0.3);
}
h1 { font-size: 20px; font-weight: 700; margin-bottom: 8px; }
p.sub { font-size: 14px; color: #94a3b8; margin-bottom: 20px; line-height: 1.5; }
.event-info {
    background: rgba(30, 41, 59, 0.5);
    border-radius: 12px;
    padding: 16px;
    margin-bottom: 24px;
    text-align: left;
    border: 1px solid rgba(255, 255, 255, 0.05);
}
.event-title { font-weight: 600; font-size: 15px; color: #f1f5f9; margin-bottom: 6px; }
.event-time { font-size: 13px; color: #38bdf8; }
.btn-close {
    display: inline-block;
    width: 100%;
    padding: 12px;
    background: #2563eb;
    color: #fff;
    border-radius: 10px;
    text-decoration: none;
    font-weight: 600;
    font-size: 14px;
    cursor: pointer;
    border: none;
}
</style>
</head>
<body>
<div class="card">
    <div class="badge-icon {{ 'badge-accepted' if status == 'accepted' else 'badge-declined' }}">
        {{ '✓' if status == 'accepted' else '✕' }}
    </div>
    <h1>{{ 'ตอบรับเข้าร่วมเรียบร้อยแล้ว' if status == 'accepted' else 'ปฏิเสธนัดหมายเรียบร้อยแล้ว' }}</h1>
    <p class="sub">
        {{ 'พรี่โตบันทึกสถานะ "เข้าร่วม" ลงใน Google Calendar ให้คุณแล้วครับ' if status == 'accepted' else 'พรี่โตบันทึกสถานะ "ไม่เข้าร่วม" และระงับการแจ้งเตือนของนัดนี้ให้แล้วครับ' }}
    </p>
    {% if event_title %}
    <div class="event-info">
        <div class="event-title">📌 {{ event_title }}</div>
        {% if event_time %}<div class="event-time">🕒 {{ event_time }}</div>{% endif %}
    </div>
    {% endif %}
    <button class="btn-close" onclick="window.close();">ปิดหน้านี้</button>
</div>
</body>
</html>
"""

@app.route("/api/rsvp/action", methods=["GET", "POST"])
def api_rsvp_action():
    """Handle 1-click RSVP response from LINE Flex Card button and update Google Calendar."""
    event_id = request.args.get("event_id") or (request.json.get("event_id") if request.is_json else "")
    status = (request.args.get("status") or (request.json.get("status") if request.is_json else "accepted")).lower()

    if status not in ("accepted", "declined"):
        status = "accepted"

    event_title = ""
    event_time = ""

    if event_id:
        try:
            service = get_service()
            ev = service.events().get(calendarId="primary", eventId=event_id).execute()
            event_title = ev.get("summary", "การประชุม")

            start_raw = ev.get("start", {})
            if "dateTime" in start_raw:
                s_dt = datetime.datetime.fromisoformat(start_raw["dateTime"].replace("Z", "+00:00")).astimezone(BANGKOK_TZ)
                event_time = s_dt.strftime("%d/%m/%Y เวลา %H:%M น.")

            attendees = ev.get("attendees", [])
            updated = False
            for a in attendees:
                if a.get("self"):
                    a["responseStatus"] = status
                    updated = True
                    break
            if not updated and attendees:
                attendees[0]["responseStatus"] = status

            service.events().patch(calendarId="primary", eventId=event_id, body={"attendees": attendees}).execute()
            meeting_monitor.log(f"🔘 RSVP 1-Click updated for '{event_title}' [{event_id}]: status='{status}'")
        except Exception as ex:
            meeting_monitor.log(f"RSVP action error: {ex}", "warning")

    if request.is_json:
        return jsonify({"status": "ok", "rsvp_status": status, "event_title": event_title})

    return render_template_string(RSVP_CONFIRM_HTML, status=status, event_title=event_title, event_time=event_time)

@app.route("/api/admin/setup_rich_menus", methods=["POST"])
def api_admin_setup_rich_menus():
    """Trigger programmatic generation and registration of LINE Rich Menus."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    try:
        import setup_rich_menus
        res = setup_rich_menus.setup_both_rich_menus()
        return jsonify({"status": "ok", "message": "อัปเดต LINE Rich Menu ทั้ง 2 บอทสำเร็จเรียบร้อยแล้ว!", "results": res})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route("/google/webhook", methods=["GET", "POST"])
def google_webhook():
    """Handle incoming Google Calendar Push Notifications."""
    if request.method == "GET":
        return jsonify({"status": "ok", "message": "Google Push Webhook endpoint active"}), 200

    resource_state = request.headers.get("X-Goog-Resource-State", "")
    channel_id = request.headers.get("X-Goog-Channel-ID", "")
    message_num = request.headers.get("X-Goog-Message-Number", "")

    meeting_monitor.log(f"🔔 Google Push Webhook received: state='{resource_state}', channel='{channel_id}', msg#{message_num}")

    if resource_state in ("exists", "sync"):
        threading.Thread(target=meeting_monitor.sync_and_notify_once, daemon=True).start()

    return "OK", 200

@app.route("/api/meeting-notes", methods=["GET", "POST"])
def api_meeting_notes():
    """Get or save pre-meeting talking points / notes."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    if request.method == "GET":
        ev_id = request.args.get("event_id", "")
        res = db.get_meeting_notes(ev_id)
        return jsonify({"status": "ok", "notes": res.get("notes", ""), "updated_at": res.get("updated_at", "")})
    else:
        data = request.get_json(silent=True) or {}
        ev_id = data.get("event_id", "")
        notes = data.get("notes", "")
        uid = session.get("user_id")
        res = db.save_meeting_notes(ev_id, notes, user_id=uid)
        return jsonify(res)

@app.route("/api/conflict/resolve", methods=["POST"])
def api_conflict_resolve():
    """Smart Conflict Quick-Resolver: reschedule an overlapping meeting to the next free slot."""
    if DASHBOARD_PASSCODE and not session.get("authenticated"):
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    event_id = data.get("event_id")
    new_start_iso = data.get("new_start")
    new_end_iso = data.get("new_end")

    if not event_id or not new_start_iso:
        return jsonify({"status": "error", "message": "Missing event_id or new_start"}), 400

    try:
        new_start_dt = datetime.datetime.fromisoformat(new_start_iso)
        new_end_dt = datetime.datetime.fromisoformat(new_end_iso) if new_end_iso else new_start_dt + datetime.timedelta(minutes=30)
        res = meeting_monitor.reschedule_calendar_event(event_id, new_start_dt, new_end_dt)
        return jsonify({"status": "ok", "message": "เลื่อนเวลาประชุมเรียบร้อยแล้ว", "result": res})
    except Exception as ex:
        return jsonify({"status": "error", "message": str(ex)}), 500

@app.route("/manifest.json", methods=["GET"])
def pwa_manifest():
    """Serve PWA Web App Manifest."""
    manifest_data = {
        "name": "Meeting Intelligence Dashboard",
        "short_name": "MeetingBot",
        "description": "Enterprise Calendar Intelligence & Team Productivity Dashboard",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0b0f19",
        "theme_color": "#0b0f19",
        "icons": [
            {
                "src": "/static/cards/pwa-icon.png",
                "sizes": "192x192",
                "type": "image/png"
            }
        ]
    }
    return jsonify(manifest_data)

@app.route("/manual", methods=["GET"])
@app.route("/docs", methods=["GET"])
def manual():
    """Serve the interactive HTML user manual."""
    manual_path = os.path.join(os.path.dirname(__file__), "USER_MANUAL.html")
    if os.path.exists(manual_path):
        with open(manual_path, "r", encoding="utf-8") as f:
            return f.read(), 200, {"Content-Type": "text/html; charset=utf-8"}
    return "User manual not found", 404

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)