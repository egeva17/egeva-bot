#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Egeva Bot Cloud Edition (Render / 24-7)
- TempVoice: Otomatik kişisel ses kanalı oluşturma, kullanıcıyı taşıma ve oda boşaldığında silme.
- Discord Log: Silinen ve düzenlenen mesajların loglanması, fotoğrafların kalıcı arşivlenmesi.
- Gelen / Giden: #gelen-giden kanalında davet takibi, hesap açılış ve katılma zamanları.
- Çevrimdışı Tarayıcı (Catchup): Başlangıçta kaçan üyeleri tespit eder.
- Web Sunucu: Render'ın 7/24 uyanık kalması için HTTP portunu dinler ve kendini uyanık tutar.
"""

import asyncio
import base64
from collections import OrderedDict, deque, defaultdict
import datetime
import fractions
import html as html_lib
import json
import logging
import os
import random
import re
import sys
import tempfile
import time
import urllib.parse
import httpx
import websockets
from aiohttp import web

# Opsiyonel Sesli Konuşma / TTS Modülleri (discord.py[voice] + davey + edge-tts + PyAV libopus)
try:
    import discord as _discord_voice_lib
    import edge_tts as _edge_tts_lib
    try:
        import av as _pyav_lib
    except Exception:
        _pyav_lib = None
    try:
        import imageio_ffmpeg as _imageio_ffmpeg_lib
    except Exception:
        _imageio_ffmpeg_lib = None
    VOICE_TTS_AVAILABLE = True
except Exception as _v_imp_err:
    _discord_voice_lib = None
    _edge_tts_lib = None
    _pyav_lib = None
    _imageio_ffmpeg_lib = None
    VOICE_TTS_AVAILABLE = False
    logging.warning(f"[VoiceTTS] Opsiyonel ses kütüphaneleri yüklü değil: {_v_imp_err}")

# --- Yapılandırma ---
BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip()
if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN ortam değişkeni tanımlı değil. Tokeni Render Environment'a ekleyin.")
APPLICATION_ID = '1492202181145923694'
GUILD_ID = '1402730772112216094'
LOG_CHANNEL_ID = '1569474522095296685'           # 📋・log
GELEN_GIDEN_CHANNEL_ID = '1402736641214382262'   # 🤪・gelen-giden
TRIGGER_CHANNEL_ID = '1581372202115276861'       # ➕・Ses Kanalı Oluştur
VOICE_CONTROL_TEXT_CHANNEL_ID = '1403757222789386381' # ✨・ses-kanalı-oluştur
CATEGORY_ID = '1403757219861762200'              # 🔊・SES KANALLARI
EGEVA_BOT_CHANNEL_ID = '1581709394880495739'     # 🤖・egeva-bot (YouTube Katıl AI Destek)
PERMANENT_VOICE_CHANNELS = {'1581372203851579574', '1403352465029730365', TRIGGER_CHANNEL_ID}
PORT = int(os.environ.get('PORT', 10000))

# YouTube Katıl + Sunucu Destekçisi (Booster / Zenginler) Rolleri
YOUTUBE_MEMBER_ROLE_IDS = {
    '1569742571154968758',  # YouTube Katıl
    '1569742571154968759',  # 🎒 ÖğrenciVa
    '1569742571154968760',  # ⚡ UzmanVa
    '1569742571154968761',  # 👑 PatronVa
    '1403085965945344111',  # Zenginler (Sunucu Booster)
}

GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '').strip()
SERPER_API_KEY = os.environ.get('SERPER_API_KEY', '').strip()
TAVILY_API_KEY = os.environ.get('TAVILY_API_KEY', '').strip()
GEMINI_MODELS = [
    'gemini-3-flash-preview',
    'gemini-3.5-flash-lite',
    'gemini-3.1-flash-lite-preview',
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, 'cached_media')
os.makedirs(CACHE_DIR, exist_ok=True)

LOG_FORMAT = '%(asctime)s [%(levelname)s] %(message)s'
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=[
    logging.StreamHandler(sys.stdout)
])

# GUILDS(1) + GUILD_MEMBERS(2) + GUILD_MODERATION(4) + GUILD_VOICE_STATES(128) + GUILD_MESSAGES(512) + DIRECT_MESSAGES(4096) + MESSAGE_CONTENT(32768)
FULL_INTENTS = 1 | 2 | 4 | 128 | 512 | 4096 | 32768
FALLBACK_INTENTS = 1 | 4 | 128 | 512 | 4096 | 32768

# --- Sunucu Güvenlik Yapılandırması ---
OWNER_USER_ID = '982357125672095774'  # Sunucu Sahibi (Muaf)
AUTO_JOIN_ROLE_ID = '1402741487137194135'  # Milletin Efendisi (Otomatik yeni üye rolü)
STAFF_EXEMPT_ROLES = {'1402731079508426752', '1402739998486433922'}  # VA, ♡
MODERATOR_ROLE_NAME = 'ModVa'
MODERATOR_ROLE_ID = os.environ.get('MODERATOR_ROLE_ID', '').strip()
if MODERATOR_ROLE_ID:
    STAFF_EXEMPT_ROLES.add(MODERATOR_ROLE_ID)
TRUSTED_BOT_IDS = {
    '1492202181145923694',  # Egeva Bot
    '282859044593598464',   # ProBot
    '282286160494067712',   # Pingcord
    '375805687529209857',   # Streamcord
    '762217899355013120',   # TempVoice
    '944016826751389717',   # Lara
    '408785106942164992',   # OwO
}
INVITE_LINK_RE = re.compile(r'(?:https?://)?(?:www\.)?(?:discord\.gg|discord\.com/invite|discordapp\.com/invite|dsc\.gg)/([a-zA-Z0-9_-]+)', re.IGNORECASE)
nuke_action_tracker = defaultdict(deque)    # actor_id -> deque[timestamps]
nuke_cooldown_tracker = {}                  # actor_id -> last_punish_ts
join_raid_tracker = deque()                 # deque[timestamps]
last_raid_alert_ts = 0.0
spam_msg_tracker = defaultdict(deque)       # user_id -> deque[(ts, mid, cid, content)]
spam_cooldown_tracker = {}                  # user_id -> last_action_ts
media_channel_tracker = defaultdict(deque)  # user_id -> deque[(ts, mid, cid, sig, item_count)]
media_spam_flagged_until = {}               # user_id -> ts until extra incoming msgs are auto-deleted

MEDIA_URL_RE = re.compile(
    r'https?://[^\s<>"]+(?:\.(?:png|jpe?g|webp|gif)(?:\?[^\s<>"]*)?|(?:cdn\.discordapp\.com|media\.discordapp\.net)/attachments/[^\s<>"]+)',
    re.IGNORECASE,
)
GIF_PROVIDER_HOST_RE = re.compile(
    r'https?://(?:[^/]*\.)?(?:tenor\.com|giphy\.com|klipy\.com|imgur\.com/t/)',
    re.IGNORECASE,
)

def _extract_media_fingerprint(msg, content):
    """Extract (has_media, total_items, normalized_signature) ignoring reaction GIF pickers."""
    atts = msg.get('attachments') or []
    sig_items = []
    for a in atts:
        fname = str(a.get('filename') or '').strip().lower()
        size = int(a.get('size') or 0)
        ctype = str(a.get('content_type') or '').split(';')[0].lower()
        sig_items.append((fname, size, ctype))

    url_matches = []
    for u in MEDIA_URL_RE.findall(content or ''):
        if not GIF_PROVIDER_HOST_RE.search(u):
            url_matches.append(u.split('?', 1)[0].lower())
    for emb in (msg.get('embeds') or []):
        if isinstance(emb, dict):
            e_type = str(emb.get('type') or '').lower()
            e_url = str(emb.get('url') or '')
            if e_type == 'gifv' or (e_url and GIF_PROVIDER_HOST_RE.search(e_url)):
                continue
            img_url = (emb.get('image') or {}).get('url') or ''
            if img_url and not GIF_PROVIDER_HOST_RE.search(img_url):
                url_matches.append(img_url.split('?', 1)[0].lower())

    if not sig_items and not url_matches:
        return False, 0, ()

    for u in url_matches:
        sig_items.append(('url', u, 0))
    sig_items.sort()
    return True, len(atts) + len(url_matches), tuple(sig_items)

cached_invites = {}
cached_vanity = {'uses': 0}
MAX_CACHE_SIZE = 30000
message_cache = OrderedDict()
active_temp_channels = set()
voice_states = {}

def get_avatar_url(user_or_author):
    aid = user_or_author.get('id')
    avatar = user_or_author.get('avatar')
    if aid and avatar:
        ext = 'gif' if str(avatar).startswith('a_') else 'png'
        return f"https://cdn.discordapp.com/avatars/{aid}/{avatar}.{ext}?size=256"
    return "https://cdn.discordapp.com/embed/avatars/0.png"

def get_account_created_timestamp(snowflake_id):
    try:
        ms = (int(snowflake_id) >> 22) + 1420070400000
        return int(ms // 1000)
    except Exception:
        return int(time.time())

LOG_IGNORED_USER_IDS = {'408785106942164992'}  # OwO Bot (log kirliliği önlemi)

def cache_message(msg):
    mid = msg.get('id')
    cid = msg.get('channel_id')
    gid = msg.get('guild_id', GUILD_ID)
    if cid == LOG_CHANNEL_ID:
        return

    author = msg.get('author', {})
    if str(author.get('id', '')) in LOG_IGNORED_USER_IDS:
        return
    raw_ts = msg.get('timestamp')
    created_ts = int(time.time())
    if raw_ts:
        try:
            dt = datetime.datetime.fromisoformat(raw_ts.replace('Z', '+00:00'))
            created_ts = int(dt.timestamp())
        except Exception:
            pass

    attachments = []
    for att in msg.get('attachments', []):
        attachments.append({
            'id': att.get('id'),
            'filename': att.get('filename'),
            'url': att.get('url'),
            'proxy_url': att.get('proxy_url'),
            'content_type': att.get('content_type', ''),
            'size': att.get('size', 0)
        })

    if len(message_cache) >= MAX_CACHE_SIZE:
        old_id, _ = message_cache.popitem(last=False)
        clean_cached_media_for_msg(old_id)

    message_cache[mid] = {
        'id': mid,
        'channel_id': cid,
        'guild_id': gid,
        'author': {
            'id': author.get('id'),
            'username': author.get('username', 'Bilinmeyen'),
            'global_name': author.get('global_name'),
            'avatar': author.get('avatar'),
            'bot': author.get('bot', False)
        },
        'content': msg.get('content', ''),
        'attachments': attachments,
        'timestamp': created_ts
    }

def clean_cached_media_for_msg(mid):
    try:
        for fname in os.listdir(CACHE_DIR):
            if fname.startswith(f"{mid}_"):
                try:
                    os.remove(os.path.join(CACHE_DIR, fname))
                except Exception:
                    pass
    except Exception:
        pass

async def precache_attachments(mid, attachments, http_client: httpx.AsyncClient):
    for att in attachments:
        ctype = att.get('content_type', '')
        fname = att.get('filename', '')
        size = att.get('size', 0)
        if size > 15 * 1024 * 1024:
            continue
        if not (ctype.startswith('image/') or fname.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp'))):
            continue
        url = att.get('url') or att.get('proxy_url')
        if not url:
            continue
        safe_name = re.sub(r'[^a-zA-Z0-9_.-]', '_', fname)
        file_path = os.path.join(CACHE_DIR, f"{mid}_{safe_name}")
        try:
            resp = await http_client.get(url, timeout=10.0)
            if resp.status_code == 200:
                with open(file_path, 'wb') as f:
                    f.write(resp.content)
        except Exception:
            pass

async def refresh_invites(http_client: httpx.AsyncClient):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        inv_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/invites", headers=headers)
        if inv_resp.status_code == 200:
            for inv in inv_resp.json():
                cached_invites[inv.get('code')] = {
                    'uses': inv.get('uses', 0),
                    'inviter': inv.get('inviter', {})
                }
        vanity_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/vanity-url", headers=headers)
        if vanity_resp.status_code == 200:
            v_data = vanity_resp.json()
            cached_vanity['uses'] = v_data.get('uses', 0)
            cached_vanity['code'] = v_data.get('code', 'egeva')
    except Exception as e:
        logging.error(f"Invite error: {e}")

async def warm_cache(http_client: httpx.AsyncClient):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers)
        if resp.status_code != 200:
            return
        channels = resp.json()
        for ch in channels:
            cid = str(ch.get('id', ''))
            if cid and cid != EGEVA_BOT_CHANNEL_ID:
                non_support_channels.add(cid)
        text_channels = [c for c in channels if c.get('type') == 0 and c.get('id') != LOG_CHANNEL_ID]
        for ch in text_channels:
            cid = ch['id']
            try:
                m_resp = await http_client.get(f"https://discord.com/api/v10/channels/{cid}/messages?limit=50", headers=headers)
                if m_resp.status_code == 200:
                    for m in m_resp.json():
                        cache_message(m)
            except Exception:
                pass
            await asyncio.sleep(0.25)
    except Exception as e:
        logging.error(f"Cache warming error: {e}")

# --- TempVoice Takibi ---
trigger_channel_ids = {TRIGGER_CHANNEL_ID}

def is_trigger_channel_obj(ch_obj):
    if not ch_obj or ch_obj.get('type') != 2:
        return False
    cid = str(ch_obj.get('id', ''))
    cname = (ch_obj.get('name') or '').lower()
    return cid == TRIGGER_CHANNEL_ID or (
        str(ch_obj.get('parent_id', '')) == CATEGORY_ID and 'ses kanalı oluştur' in cname
    )

def is_permanent_voice_channel(cid, cname=''):
    return (
        str(cid) in PERMANENT_VOICE_CHANNELS
        or str(cid) in trigger_channel_ids
        or 'ses kanalı oluştur' in (cname or '').lower()
    )

voice_states_hydrated = False

async def cleanup_orphaned_voice_channels(http_client: httpx.AsyncClient):
    if not voice_states_hydrated:
        logging.info("[Voice] Skipping startup cleanup until GUILD_CREATE hydrates voice_states.")
        return
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers)
        if resp.status_code != 200:
            return
        for ch in resp.json():
            if is_trigger_channel_obj(ch):
                trigger_channel_ids.add(ch['id'])
                continue
            if ch.get('type') == 2 and ch.get('parent_id') == CATEGORY_ID:
                cid = str(ch['id'])
                cname = ch.get('name', '')
                if is_permanent_voice_channel(cid, cname):
                    continue
                if cid not in active_temp_channels and not cname.endswith("Odası"):
                    continue
                occupied = sum(1 for uid, vcid in voice_states.items() if str(vcid or '') == cid)
                if occupied == 0:
                    await http_client.delete(f"https://discord.com/api/v10/channels/{cid}", headers=headers)
                    active_temp_channels.discard(cid)
                    logging.info(f"[Voice] Deleted empty temp room on sync: {cname} ({cid})")
    except Exception as e:
        logging.error(f"Voice cleanup error: {e}")

async def _delete_msg_later(channel_id, msg_id, delay_sec, http_client: httpx.AsyncClient):
    await asyncio.sleep(delay_sec)
    try:
        await http_client.delete(
            f"https://discord.com/api/v10/channels/{channel_id}/messages/{msg_id}",
            headers={'Authorization': f'Bot {BOT_TOKEN}'}
        )
    except Exception:
        pass

async def create_temp_voice(user_id, member_data, http_client: httpx.AsyncClient):
    user = member_data.get('user', {})
    display_name = member_data.get('nick') or user.get('global_name') or user.get('username') or 'Kullanıcı'
    channel_name = f"🔊・{display_name}'in Odası"
    payload = {
        "name": channel_name,
        "type": 2,
        "parent_id": CATEGORY_ID,
        "user_limit": 0,
        "permission_overwrites": [
            {"id": GUILD_ID, "type": 0, "allow": "1048576", "deny": "0"},
            {"id": user_id, "type": 1, "allow": "30408720", "deny": "0"},
            {"id": "1579163935318212849", "type": 0, "allow": "3146752", "deny": "0"}
        ]
    }
    headers = {'Authorization': f'Bot {BOT_TOKEN}', 'Content-Type': 'application/json'}
    resp = await http_client.post(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers, json=payload)
    if resp.status_code in (200, 201):
        new_cid = resp.json()['id']
        active_temp_channels.add(new_cid)
        await http_client.patch(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{user_id}",
            headers=headers,
            json={"channel_id": new_cid}
        )
        try:
            panel_msg = {
                "content": f"<@{user_id}>",
                "allowed_mentions": {"users": [str(user_id)]},
                "embeds": [{
                    "title": "👑 Ses Odan Hazır!",
                    "description": (
                        f"🔊 **Kanalın:** <#{new_cid}> (**Limitsiz**)\n"
                        f"🔒 Aşağıdaki butona basarak **sadece senin görebileceğin** yönetim panelini açabilir; kişi limiti, kilit, isim değiştirme ve kapatma işlemlerini yapabilirsin."
                    ),
                    "color": 0x2ECC71,
                    "footer": {"text": "Egeva TempVoice • Bu bildirim 90 saniye içinde otomatik temizlenir"}
                }],
                "components": [{
                    "type": 1,
                    "components": [{
                        "type": 2,
                        "style": 3,
                        "label": "👑 Odamı Yönet (Özel)",
                        "custom_id": f"tv_panel_{new_cid}_{user_id}"
                    }]
                }]
            }
            m_resp = await http_client.post(
                f"https://discord.com/api/v10/channels/{VOICE_CONTROL_TEXT_CHANNEL_ID}/messages",
                headers=headers,
                json=panel_msg
            )
            if m_resp.status_code in (200, 201):
                mid = m_resp.json().get('id')
                if mid:
                    asyncio.create_task(_delete_msg_later(VOICE_CONTROL_TEXT_CHANNEL_ID, mid, 90, http_client))
        except Exception as e:
            logging.error(f"TempVoice panel prompt error: {e}")
        return new_cid
    return None

async def check_and_delete_empty_channel(channel_id, http_client: httpx.AsyncClient):
    if is_permanent_voice_channel(channel_id) or channel_id not in active_temp_channels:
        return
    await asyncio.sleep(2)
    count = sum(1 for uid, cid in voice_states.items() if cid == channel_id)
    if count > 0:
        return
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        ch_resp = await http_client.get(f"https://discord.com/api/v10/channels/{channel_id}", headers=headers)
        if ch_resp.status_code == 200 and ch_resp.json().get('type') == 2 and ch_resp.json().get('parent_id') == CATEGORY_ID:
            await http_client.delete(f"https://discord.com/api/v10/channels/{channel_id}", headers=headers)
            active_temp_channels.discard(channel_id)
    except Exception:
        pass

# --- Sunucu Güvenlik Kalkanı (Anti-Nuke, Anti-Bot-Add, Anti-Raid, Anti-Spam) ---

async def send_security_alert(title, description, color, fields, http_client: httpx.AsyncClient):
    headers = {'Authorization': f'Bot {BOT_TOKEN}', 'Content-Type': 'application/json'}
    embed = {
        'title': title,
        'description': description,
        'color': color,
        'fields': fields or [],
        'footer': {'text': 'Egeva Güvenlik Sistemi • Otomatik Koruma'},
        'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    try:
        await http_client.post(
            f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
            headers=headers,
            json={'embeds': [embed], 'allowed_mentions': {'parse': []}}
        )
    except Exception as e:
        logging.error(f"Security alert send error: {e}")

async def timeout_member(uid, seconds, reason, http_client: httpx.AsyncClient):
    if str(uid) == OWNER_USER_ID:
        return False
    headers = {
        'Authorization': f'Bot {BOT_TOKEN}',
        'Content-Type': 'application/json',
        'X-Audit-Log-Reason': reason[:120]
    }
    until_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)).isoformat()
    try:
        r = await http_client.patch(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
            headers=headers,
            json={'communication_disabled_until': until_iso}
        )
        return r.status_code in (200, 204)
    except Exception:
        return False

async def strip_member_roles_or_kick(uid, is_bot, reason, http_client: httpx.AsyncClient):
    if str(uid) in (OWNER_USER_ID, APPLICATION_ID):
        return "Muaf"
    headers = {
        'Authorization': f'Bot {BOT_TOKEN}',
        'Content-Type': 'application/json',
        'X-Audit-Log-Reason': reason[:120]
    }
    actions_done = []
    try:
        if is_bot:
            kr = await http_client.delete(f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}", headers=headers)
            if kr.status_code in (200, 204):
                actions_done.append("Bot Atıldı (Kick)")
        else:
            until_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)).isoformat()
            pr = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers=headers,
                json={'roles': [], 'communication_disabled_until': until_iso}
            )
            if pr.status_code in (200, 204):
                actions_done.append("Tüm Roller Alındı + 24 Saat Timeout")
            else:
                kr = await http_client.delete(f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}", headers=headers)
                if kr.status_code in (200, 204):
                    actions_done.append("Kullanıcı Atıldı (Kick)")
    except Exception as e:
        logging.error(f"Neutralize error for {uid}: {e}")
    return ", ".join(actions_done) if actions_done else "Yetki Sınırı Nedeniyle Manuel Kontrol Gerekli"

async def ensure_modva_role(http_client: httpx.AsyncClient):
    """Least-privilege moderator role: kick and timeout only."""
    headers = {
        'Authorization': f'Bot {BOT_TOKEN}',
        'Content-Type': 'application/json',
        'X-Audit-Log-Reason': 'ModVa moderator role synchronized safely'
    }
    permissions = str((1 << 1) | (1 << 40))  # KICK_MEMBERS + MODERATE_MEMBERS
    role_payload = {
        'name': MODERATOR_ROLE_NAME,
        'permissions': permissions,
        'color': 0x5865F2,
        'colors': {
            'primary_color': 0x5865F2,
            'secondary_color': 0xEB459E,
            'tertiary_color': None
        },
        'hoist': True,
        'mentionable': False,
    }

    roles_resp = await http_client.get(
        f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles",
        headers=headers
    )
    if roles_resp.status_code != 200:
        return None, f"Rol listesi alınamadı (HTTP {roles_resp.status_code})"

    roles = roles_resp.json()
    mod_role = next((role for role in roles if role.get('name') == MODERATOR_ROLE_NAME), None)
    if mod_role:
        role_id = str(mod_role['id'])
        STAFF_EXEMPT_ROLES.add(role_id)
        return role_id, "Mevcut ModVa rolü korundu (izinlere dokunulmadı)"
    else:
        role_resp = await http_client.post(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles",
            headers=headers,
            json=role_payload
        )
        if role_resp.status_code in (200, 201):
            mod_role = role_resp.json()
            role_id = str(mod_role['id'])

    if role_resp.status_code not in (200, 201):
        return None, f"Rol oluşturulamadı/güncellenemedi (HTTP {role_resp.status_code})"

    STAFF_EXEMPT_ROLES.add(role_id)

    va_role = next((r for r in roles if str(r.get('id')) == '1402731079508426752'), None)
    if va_role:
        target_pos = max(1, int(va_role.get('position', 138)) - 1)
        await http_client.patch(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles",
            headers=headers,
            json=[{'id': role_id, 'position': target_pos}]
        )
    else:
        bot_member_resp = await http_client.get(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{APPLICATION_ID}",
            headers=headers
        )
        if bot_member_resp.status_code == 200:
            bot_role_ids = {str(rid) for rid in bot_member_resp.json().get('roles', [])}
            bot_positions = [role['position'] for role in roles if str(role['id']) in bot_role_ids]
            if bot_positions:
                await http_client.patch(
                    f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles",
                    headers=headers,
                    json=[{'id': role_id, 'position': max(1, max(bot_positions) - 1)}]
                )

    return role_id, "ModVa rolü oluşturuldu/güncellendi"

async def guard_unauthorized_bot_add(user, http_client: httpx.AsyncClient):
    bot_id = str(user.get('id', '0'))
    bot_name = user.get('username', 'Bilinmeyen Bot')
    if bot_id in TRUSTED_BOT_IDS:
        return

    await asyncio.sleep(1.0)
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    actor_id = None
    try:
        r = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/audit-logs?action_type=28&limit=5", headers=headers)
        if r.status_code == 200:
            for entry in r.json().get('audit_log_entries', []):
                if str(entry.get('target_id')) == bot_id:
                    actor_id = str(entry.get('user_id'))
                    break
    except Exception as e:
        logging.error(f"Bot-add audit check error: {e}")

    if actor_id == OWNER_USER_ID:
        await send_security_alert(
            "🤖 Sunucuya Yeni Bot Eklendi (Kurucu Onaylı)",
            f"Sunucu sahibi <@{OWNER_USER_ID}> tarafından <@{bot_id}> (`{bot_name}`) sunucuya eklendi.",
            0x3498DB,
            [{'name': 'Bot ID', 'value': f"`{bot_id}`", 'inline': True}],
            http_client
        )
        return

    # İzinsiz bot ekleme girişimi -> Botu at + ekleyen kişinin rollerini al
    bot_res = await strip_member_roles_or_kick(bot_id, True, "İzinsiz bot ekleme engellendi", http_client)
    actor_res = "Tespit edilemedi"
    if actor_id and actor_id != OWNER_USER_ID:
        actor_res = await strip_member_roles_or_kick(actor_id, False, "İzinsiz bot ekleme girişimi", http_client)

    await send_security_alert(
        "🚨 İZİNSİZ BOT EKLEME ENGELLENDİ!",
        f"Güvenlik listesinde olmayan bir bot sunucuya eklendi ve anında müdahale edildi.",
        0xE74C3C,
        [
            {'name': '🤖 Bot', 'value': f"`{bot_name}` (`{bot_id}`)\nİşlem: **{bot_res}**", 'inline': True},
            {'name': '👤 Ekleyen Kişi', 'value': f"{f'<@{actor_id}>' if actor_id else 'Bilinmiyor'} (`{actor_id or '?'}`)\nİşlem: **{actor_res}**", 'inline': True}
        ],
        http_client
    )

async def check_anti_nuke(event_type, data, http_client: httpx.AsyncClient):
    if event_type in ('CHANNEL_CREATE', 'CHANNEL_DELETE'):
        if data.get('type') == 2 and data.get('parent_id') == CATEGORY_ID:
            return  # TempVoice geçici oda oluşturma/silme normal işlem

    audit_action_map = {
        'CHANNEL_CREATE': 10,
        'CHANNEL_DELETE': 12,
        'MEMBER_KICK': 20,
        'GUILD_BAN_ADD': 22,
        'GUILD_ROLE_CREATE': 30,
        'GUILD_ROLE_DELETE': 32,
        'WEBHOOKS_UPDATE': 50,
    }
    action_type = audit_action_map.get(event_type)
    if not action_type:
        return

    await asyncio.sleep(0.8)
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    actor_id = None
    target_id = str(data.get('id') or data.get('user', {}).get('id') or data.get('channel_id') or '')
    users_by_id = {}
    try:
        r = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/audit-logs?action_type={action_type}&limit=4", headers=headers)
        if r.status_code == 200:
            payload = r.json()
            users_by_id = {str(u.get('id')): u for u in payload.get('users', [])}
            for entry in payload.get('audit_log_entries', []):
                eid = int(entry.get('id', 0))
                ets = ((eid >> 22) + 1420070400000) / 1000.0
                if time.time() - ets > 20:
                    continue
                if target_id and str(entry.get('target_id', '')) == target_id:
                    actor_id = str(entry.get('user_id'))
                    break
                if not actor_id:
                    actor_id = str(entry.get('user_id'))
    except Exception as e:
        logging.error(f"Anti-nuke audit error: {e}")
        return

    if not actor_id or actor_id in (OWNER_USER_ID, APPLICATION_ID):
        return

    # ModVa yetkilileri için (örn. pacali): sadece arka arkaya BAN veya arka arkaya KANAL SİLME olursa müdahale et
    is_modva_actor = False
    try:
        m_chk = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{actor_id}", headers=headers, timeout=6.0)
        if m_chk.status_code == 200:
            actor_roles = {str(rid) for rid in (m_chk.json().get('roles') or [])}
            if actor_roles & STAFF_EXEMPT_ROLES or '1579163935318212849' in actor_roles or actor_id == '474659327647547393':
                is_modva_actor = True
    except Exception:
        pass

    if is_modva_actor and event_type not in ('GUILD_BAN_ADD', 'CHANNEL_DELETE'):
        return

    # Webhook oluşturulursa izinsiz webhookları temizle (Streamcord hariç)
    if event_type == 'WEBHOOKS_UPDATE' and actor_id not in ('375805687529209857',):
        ch_id = data.get('channel_id')
        if ch_id:
            try:
                wr = await http_client.get(f"https://discord.com/api/v10/channels/{ch_id}/webhooks", headers=headers)
                if wr.status_code == 200:
                    for wh in wr.json():
                        if str(wh.get('user', {}).get('id', '')) == actor_id:
                            await http_client.delete(
                                f"https://discord.com/api/v10/webhooks/{wh['id']}",
                                headers={**headers, 'X-Audit-Log-Reason': 'İzinsiz webhook engellendi'}
                            )
            except Exception:
                pass

    now = time.time()
    dq = nuke_action_tracker[actor_id]
    dq.append((now, event_type))
    while dq and now - dq[0][0] > 15.0:
        dq.popleft()

    if is_modva_actor:
        recent_bans = sum(1 for _, ev in dq if ev == 'GUILD_BAN_ADD')
        recent_ch_dels = sum(1 for _, ev in dq if ev == 'CHANNEL_DELETE')
        triggered = (recent_bans >= 2) or (recent_ch_dels >= 2)
    else:
        triggered = len(dq) >= 2

    if triggered and (now - nuke_cooldown_tracker.get(actor_id, 0.0) > 25.0):
        nuke_cooldown_tracker[actor_id] = now
        is_bot = bool(users_by_id.get(actor_id, {}).get('bot', False))
        action_summary = ", ".join(ev for _, ev in dq)
        result_txt = await strip_member_roles_or_kick(actor_id, is_bot, f"Anti-Nuke Koruması ({event_type})", http_client)
        await send_security_alert(
            "🚨 ANTI-NUKE MÜDAHALESİ!",
            f"<@{actor_id}> (`{actor_id}`) kısa sürede **toplu yıkıcı işlem** yaptığı için güvenlik sistemi devreye girdi!",
            0x992D22,
            [
                {'name': '⚡ Tespit Edilen İşlemler (15sn)', 'value': f"`{action_summary}`", 'inline': False},
                {'name': '🛡️ Uygulanan Müdahale', 'value': f"**{result_txt}**", 'inline': False}
            ],
            http_client
        )

async def check_join_shield(uid, created_ts, http_client: httpx.AsyncClient):
    global last_raid_alert_ts
    now = time.time()
    join_raid_tracker.append(now)
    while join_raid_tracker and now - join_raid_tracker[0] > 15.0:
        join_raid_tracker.popleft()

    if len(join_raid_tracker) >= 6 and (now - last_raid_alert_ts > 30.0):
        last_raid_alert_ts = now
        await send_security_alert(
            "🚨 ANTI-RAID UYARISI (Toplu Giriş Tespit Edildi)",
            f"Son **15 saniyede {len(join_raid_tracker)} kullanıcı** sunucuya katıldı! Saldırı (Raid) ihtimaline karşı takip ediliyor.",
            0xE67E22,
            [{'name': 'Son Katılan Üye', 'value': f"<@{uid}> (`{uid}`)", 'inline': True}],
            http_client
        )

    account_age_days = (now - created_ts) / 86400.0
    if account_age_days < 3:
        await send_security_alert(
            "⚠️ Yeni Açılmış Hesap Katıldı",
            f"<@{uid}> (`{uid}`) sunucuya katıldı ancak hesabı henüz **{max(0, int(account_age_days * 24))} saatlik**.",
            0xF1C40F,
            [{'name': 'Hesap Açılışı', 'value': f"<t:{created_ts}:F> (<t:{created_ts}:R>)", 'inline': False}],
            http_client
        )

async def handle_message_security(msg, http_client: httpx.AsyncClient):
    cid = str(msg.get('channel_id', ''))
    if cid == LOG_CHANNEL_ID or msg.get('webhook_id'):
        return
    author = msg.get('author', {})
    if author.get('bot'):
        return
    uid = str(author.get('id', ''))
    if not uid or uid == OWNER_USER_ID:
        return

    mid = str(msg.get('id', ''))
    content = msg.get('content', '') or ''
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    now = time.time()

    # 0. Çoklu Kanal Görsel / MrBeast Virüs Spam Koruması (Yetkililer dahil — yalnızca sunucu sahibi muaf)
    if now < media_spam_flagged_until.get(uid, 0.0):
        try:
            await http_client.delete(f"https://discord.com/api/v10/channels/{cid}/messages/{mid}", headers=headers)
        except Exception:
            pass
        return

    has_media, media_count, media_sig = _extract_media_fingerprint(msg, content)
    if has_media:
        mdq = media_channel_tracker[uid]
        mdq.append((now, mid, cid, media_sig, media_count))
        while mdq and now - mdq[0][0] > 60.0:
            mdq.popleft()

        recent_45s = [x for x in mdq if now - x[0] <= 45.0]
        distinct_channels_45s = {x[2] for x in recent_45s}
        dup_multi_other_ch = (
            media_count >= 2
            and any(x[2] != cid and x[3] == media_sig and x[4] >= 2 for x in mdq)
        )

        if dup_multi_other_ch or len(distinct_channels_45s) >= 3:
            if now - spam_cooldown_tracker.get(f"media:{uid}", 0.0) > 20.0:
                spam_cooldown_tracker[f"media:{uid}"] = now
                media_spam_flagged_until[uid] = now + 30.0

                to_delete = {}
                for _, m_id, c_id, _, _ in list(mdq):
                    to_delete[(c_id, m_id)] = True
                for _, s_mid, s_cid, _ in list(spam_msg_tracker.get(uid, ())):
                    to_delete[(s_cid, s_mid)] = True

                mdq.clear()
                if uid in spam_msg_tracker:
                    spam_msg_tracker[uid].clear()

                reason_label = (
                    "2 farklı kanalda aynı çoklu görsel seti (Virüs/Scam şüphesi)"
                    if dup_multi_other_ch
                    else f"45 sn içinde {len(distinct_channels_45s)} farklı kanala görsel spamı"
                )
                timed_out = await timeout_member(
                    uid,
                    7 * 24 * 3600,
                    "Çoklu kanal görsel spamı / Hesap çalınma şüphesi",
                    http_client,
                )

                deleted_count = 0
                affected_cids = []
                for dc_id, dm_id in to_delete.keys():
                    if dc_id not in affected_cids:
                        affected_cids.append(dc_id)
                    try:
                        dr = await http_client.delete(
                            f"https://discord.com/api/v10/channels/{dc_id}/messages/{dm_id}",
                            headers=headers,
                        )
                        if dr.status_code in (200, 204, 404):
                            deleted_count += 1
                    except Exception:
                        pass

                ch_mentions = ", ".join(f"<#{c}>" for c in affected_cids[:8]) or f"<#{cid}>"
                timeout_status = "**7 Gün Timeout uygulandı**" if timed_out else "**Timeout atılamadı (yüksek rol yetkisi) — yalnızca mesajlar silindi**"
                await send_security_alert(
                    "🚨 Çoklu Kanal Görsel / Hesap Çalınma Spamı Engellendi",
                    f"<@{uid}> (`{uid}`) birden fazla kanalda art arda görsel paylaşımı yaptığı için durduruldu.",
                    0xE74C3C,
                    [
                        {'name': 'Tetikleme Sebebi', 'value': reason_label, 'inline': False},
                        {'name': 'İşlem', 'value': f"{timeout_status} • **{deleted_count}** mesaj silindi", 'inline': True},
                        {'name': 'Kanallar', 'value': ch_mentions, 'inline': True},
                    ],
                    http_client,
                )
            else:
                try:
                    await http_client.delete(f"https://discord.com/api/v10/channels/{cid}/messages/{mid}", headers=headers)
                except Exception:
                    pass
            return

    member_roles = set(str(r) for r in msg.get('member', {}).get('roles', []))
    if member_roles & STAFF_EXEMPT_ROLES:
        return

    # 1. Davet Linki Yedek Koruması
    for m in INVITE_LINK_RE.finditer(content):
        if m.group(1).lower() != 'egeva':
            try:
                await http_client.delete(f"https://discord.com/api/v10/channels/{cid}/messages/{mid}", headers=headers)
            except Exception:
                pass
            await timeout_member(uid, 300, "İzinsiz Discord davet linki", http_client)
            if time.time() - spam_cooldown_tracker.get(uid, 0.0) > 10.0:
                spam_cooldown_tracker[uid] = time.time()
                await send_security_alert(
                    "🔗 İzinsiz Davet Linki Engellendi",
                    f"<@{uid}> tarafından <#{cid}> kanalında paylaşılan davet linki silindi ve kullanıcıya **5 dk Timeout** uygulandı.",
                    0xE74C3C,
                    [{'name': 'İçerik', 'value': f"```{content[:250]}```", 'inline': False}],
                    http_client
                )
            return

    # 2. Toplu Etiket Yedek Koruması
    mentions_count = len(msg.get('mentions', [])) + len(msg.get('mention_roles', []))
    if mentions_count >= 5 or msg.get('mention_everyone'):
        try:
            await http_client.delete(f"https://discord.com/api/v10/channels/{cid}/messages/{mid}", headers=headers)
        except Exception:
            pass
        await timeout_member(uid, 600, "Toplu etiket spamı", http_client)
        if time.time() - spam_cooldown_tracker.get(uid, 0.0) > 10.0:
            spam_cooldown_tracker[uid] = time.time()
            await send_security_alert(
                "📢 Toplu Etiket Engellendi",
                f"<@{uid}> (<#{cid}>) toplu etiket attığı için mesajı silindi ve **10 dk Timeout** uygulandı.",
                0xE74C3C,
                [{'name': 'Etiket Sayısı', 'value': str(mentions_count), 'inline': True}],
                http_client
            )
        return

    # 3. Anti-Flood / Tekrarlayan Mesaj Spam Koruması
    now = time.time()
    dq = spam_msg_tracker[uid]
    norm_txt = content.strip().lower()
    dq.append((now, mid, cid, norm_txt))
    while dq and now - dq[0][0] > 8.0:
        dq.popleft()

    recent_6s = [x for x in dq if now - x[0] <= 5.5]
    repeat_cnt = sum(1 for x in dq if norm_txt and len(norm_txt) >= 3 and x[3] == norm_txt)

    if len(recent_6s) >= 5 or repeat_cnt >= 3:
        if now - spam_cooldown_tracker.get(uid, 0.0) > 15.0:
            spam_cooldown_tracker[uid] = now
            await timeout_member(uid, 600, "Chat Flood / Spam Koruması", http_client)
            for _, smid, scid, _ in list(dq):
                try:
                    await http_client.delete(f"https://discord.com/api/v10/channels/{scid}/messages/{smid}", headers=headers)
                except Exception:
                    pass
            dq.clear()
            await send_security_alert(
                "⚡ Chat Spam / Flood Engellendi",
                f"<@{uid}> (<#{cid}>) hızlı/tekrarlı spam mesaj gönderdiği için mesajları silindi ve **10 dk Timeout** uygulandı.",
                0xE67E22,
                [{'name': 'Sebep', 'value': 'Tekrarlı mesaj spamı' if repeat_cnt >= 3 else 'Hızlı mesaj floodu', 'inline': True}],
                http_client
            )

async def handle_member_join(data, http_client: httpx.AsyncClient):
    user = data.get('user', {})
    uid = user.get('id', '0')
    if user.get('bot'):
        asyncio.create_task(guard_unauthorized_bot_add(user, http_client))
    username = user.get('username', 'Bilinmeyen')
    display_name = data.get('nick') or user.get('global_name') or username
    avatar_url = get_avatar_url(user)
    
    joined_raw = data.get('joined_at')
    joined_ts = int(time.time())
    if joined_raw:
        try:
            dt = datetime.datetime.fromisoformat(joined_raw.replace('Z', '+00:00'))
            joined_ts = int(dt.timestamp())
        except Exception:
            pass
            
    created_ts = get_account_created_timestamp(uid)
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    if not user.get('bot'):
        asyncio.create_task(check_join_shield(uid, created_ts, http_client))
        try:
            await http_client.put(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}/roles/{AUTO_JOIN_ROLE_ID}",
                headers={**headers, 'X-Audit-Log-Reason': 'AutoRole'}
            )
        except Exception as re_err:
            logging.error(f"AutoRole assign error for {uid}: {re_err}")
    used_invite_info = "🌟 **Özel Sunucu Bağlantısı** (`discord.gg/egeva`)"
    
    try:
        new_inv_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/invites", headers=headers)
        new_vanity_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/vanity-url", headers=headers)
        found = False
        if new_inv_resp.status_code == 200:
            for inv in new_inv_resp.json():
                code = inv.get('code')
                cur_uses = inv.get('uses', 0)
                old_uses = cached_invites.get(code, {}).get('uses', 0)
                if cur_uses > old_uses:
                    inviter = inv.get('inviter', {})
                    inviter_id = inviter.get('id', '0')
                    inviter_name = inviter.get('global_name') or inviter.get('username') or 'Kullanıcı'
                    used_invite_info = f"📨 [**@{inviter_name}**](https://discord.com/users/{inviter_id})\n└ Davet Kodu: `{code}` • Toplam Davet: **{cur_uses}**"
                    found = True
                    cached_invites[code] = {'uses': cur_uses, 'inviter': inviter}
                    break
                else:
                    cached_invites[code] = {'uses': cur_uses, 'inviter': inv.get('inviter', {})}

        if not found and new_vanity_resp.status_code == 200:
            v_data = new_vanity_resp.json()
            cur_vanity_uses = v_data.get('uses', 0)
            used_invite_info = f"🌟 **Özel Sunucu Bağlantısı** (`discord.gg/{v_data.get('code', 'egeva')}`)\n└ Toplam Kullanım: **{cur_vanity_uses}**"
            cached_vanity['uses'] = cur_vanity_uses
    except Exception as e:
        logging.error(f"Invite check error: {e}")

    member_count = "?"
    try:
        g_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}?with_counts=true", headers=headers)
        if g_resp.status_code == 200:
            member_count = g_resp.json().get('approximate_member_count', '?')
    except Exception:
        pass

    profile_link = f"[**@{display_name}**](https://discord.com/users/{uid})"
    embed = {
        'title': '👋 Aramıza Hoş Geldin!',
        'color': 0x57F287,
        'thumbnail': {'url': avatar_url},
        'description': f"Aramıza hoş geldin {profile_link}! Seninle birlikte **{member_count}** kişi olduk! 🎉",
        'fields': [
            {'name': '👤 Kullanıcı:', 'value': f"{profile_link}\n(`@{username}`)", 'inline': True},
            {'name': '🆔 Kullanıcı ID:', 'value': f"`{uid}`", 'inline': True},
            {'name': '🕒 Katılma Zamanı:', 'value': f"<t:{joined_ts}:f>\n(<t:{joined_ts}:R>)", 'inline': True},
            {'name': '📅 Hesap Oluşturulma:', 'value': f"<t:{created_ts}:f>\n(<t:{created_ts}:R>)", 'inline': True},
            {'name': '🔗 Davet Eden & Bağlantı:', 'value': used_invite_info, 'inline': False}
        ],
        'footer': {'text': f"Egeva Topluluğu • Üye #{member_count}"},
        'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    await http_client.post(f"https://discord.com/api/v10/channels/{GELEN_GIDEN_CHANNEL_ID}/messages", headers=headers, json={'embeds': [embed]})

async def handle_member_leave(data, http_client: httpx.AsyncClient):
    user = data.get('user', {})
    uid = user.get('id', '0')
    username = user.get('username', 'Bilinmeyen')
    display_name = user.get('global_name') or username
    avatar_url = get_avatar_url(user)
    now_ts = int(time.time())
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    member_count = "?"
    try:
        g_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}?with_counts=true", headers=headers)
        if g_resp.status_code == 200:
            member_count = g_resp.json().get('approximate_member_count', '?')
    except Exception:
        pass

    profile_link = f"[**@{display_name}**](https://discord.com/users/{uid})"
    embed = {
        'title': '🚪 Bir Üye Sunucudan Ayrıldı',
        'color': 0xED4245,
        'thumbnail': {'url': avatar_url},
        'description': f"{profile_link} (`@{username}`) sunucudan ayrıldı. Kalan üye sayısı: **{member_count}**",
        'fields': [
            {'name': '👤 Kullanıcı:', 'value': f"{profile_link}\n(`@{username}`)", 'inline': True},
            {'name': '🆔 Kullanıcı ID:', 'value': f"`{uid}`", 'inline': True},
            {'name': '🕒 Ayrılma Saati:', 'value': f"<t:{now_ts}:f> (<t:{now_ts}:R>)", 'inline': False}
        ],
        'footer': {'text': f"Egeva Topluluğu • Kalan Üye: {member_count}"},
        'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    await http_client.post(f"https://discord.com/api/v10/channels/{GELEN_GIDEN_CHANNEL_ID}/messages", headers=headers, json={'embeds': [embed]})

async def catchup_missed_joins(http_client: httpx.AsyncClient):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        msgs_resp = await http_client.get(f"https://discord.com/api/v10/channels/{GELEN_GIDEN_CHANNEL_ID}/messages?limit=50", headers=headers)
        welcomed_ids = set()
        if msgs_resp.status_code == 200:
            for m in msgs_resp.json():
                for e in m.get('embeds', []):
                    for f in e.get('fields', []):
                        if 'ID' in f.get('name', ''):
                            welcomed_ids.add(f.get('value', '').replace('`', '').strip())
                    for match in re.findall(r'<@!?(\d+)>|discord\.com/users/(\d+)', e.get('description', '')):
                        uid_m = match[0] or match[1]
                        if uid_m:
                            welcomed_ids.add(uid_m)

        # Son 48 saatte katılıp gelen-giden mesajı veya AutoRole'ü kaçan gerçek üyeleri tara
        missed_members = []
        mem_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/members?limit=1000", headers=headers)
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        if mem_resp.status_code == 200:
            members = mem_resp.json()
            for m in members:
                u = m.get('user', {})
                uid = u.get('id')
                if not uid or u.get('bot'):
                    continue
                jraw = m.get('joined_at')
                if not jraw:
                    continue
                try:
                    jdt = datetime.datetime.fromisoformat(jraw.replace('Z', '+00:00'))
                    age_hours = (now_utc - jdt).total_seconds() / 3600.0
                except Exception:
                    continue
                if age_hours <= 48 and uid not in welcomed_ids:
                    missed_members.append((jdt, m))

        missed_members.sort(key=lambda x: x[0])
        if missed_members:
            logging.info(f"[Catchup] Kaçırılan {len(missed_members)} üye bulundu, gelen-giden ve rol tamamlanıyor...")
        for _jdt, member_obj in missed_members:
            uid = member_obj.get('user', {}).get('id')
            await handle_member_join(member_obj, http_client)
            welcomed_ids.add(uid)
            await asyncio.sleep(1.2)
    except Exception as ex:
        logging.error(f"Catchup scanner error: {ex}")

async def handle_message_delete(data, http_client: httpx.AsyncClient):
    mid = data.get('id')
    cid = data.get('channel_id')
    if cid == LOG_CHANNEL_ID:
        return

    cached = message_cache.pop(mid, None)
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    if cached:
        author = cached['author']
        if str(author.get('id', '')) in LOG_IGNORED_USER_IDS:
            clean_cached_media_for_msg(mid)
            return
        author_name = author.get('global_name') or author.get('username') or 'Kullanıcı'
        content = cached.get('content', '')
        sent_ts = cached.get('timestamp', int(time.time()))
        attachments = cached.get('attachments', [])

        embed = {
            'title': '🗑️ Bir Mesaj Silindi',
            'color': 0xED4245,
            'author': {'name': f"{author_name} (@{author.get('username')})", 'icon_url': get_avatar_url(author)},
            'description': f"👤 **Kullanıcı:** <@{author.get('id')}>\n📍 **Kanal:** <#{cid}>\n🕒 **Gönderilme:** <t:{sent_ts}:R> (<t:{sent_ts}:f>)",
            'fields': [{'name': '💬 Silinen Mesaj İçeriği:', 'value': f">>> {content[:1015]}" if content else "*Metin yok*", 'inline': False}],
            'footer': {'text': f"Mesaj ID: {mid} • Egeva Log Sistemi"},
            'timestamp': now_iso
        }

        found_files = []
        if attachments:
            att_lines = []
            for idx, att in enumerate(attachments):
                fname = att.get('filename', f'file_{idx}')
                att_lines.append(f"• `{fname}` ({round(att.get('size', 0)/1024, 1)} KB)")
                safe_name = re.sub(r'[^a-zA-Z0-9_.-]', '_', fname)
                fpath = os.path.join(CACHE_DIR, f"{mid}_{safe_name}")
                file_bytes = None
                if os.path.exists(fpath):
                    with open(fpath, 'rb') as f:
                        file_bytes = f.read()
                elif att.get('url'):
                    try:
                        r = await http_client.get(att.get('url'), timeout=5.0)
                        if r.status_code == 200:
                            file_bytes = r.content
                    except Exception:
                        pass
                if file_bytes and len(found_files) < 4:
                    found_files.append((f"silinen_{safe_name}", file_bytes, att.get('content_type', 'image/png') or 'image/png'))

            embed['fields'].append({'name': f"📎 Silinen Ek Dosyalar ({len(attachments)}):", 'value': '\n'.join(att_lines), 'inline': False})

        if found_files:
            main_fn, _, _ = found_files[0]
            embed['image'] = {'url': f"attachment://{main_fn}"}
            payload_att = [{'id': i, 'filename': fn, 'description': 'Silinen Medya'} for i, (fn, _, _) in enumerate(found_files)]
            files_dict = {f'files[{i}]': (fn, fb, fm) for i, (fn, fb, fm) in enumerate(found_files)}
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers=headers,
                data={'payload_json': json.dumps({'embeds': [embed], 'attachments': payload_att})},
                files=files_dict
            )
        else:
            await http_client.post(f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages", headers=headers, json={'embeds': [embed]})
        clean_cached_media_for_msg(mid)

async def handle_message_update(data, http_client: httpx.AsyncClient):
    mid = data.get('id')
    cid = data.get('channel_id')
    if cid == LOG_CHANNEL_ID or data.get('content') is None:
        return
    cached = message_cache.get(mid)
    if not cached or cached.get('content') == data.get('content'):
        if not cached:
            cache_message(data)
        return

    author = cached.get('author', {})
    if str(author.get('id', '')) in LOG_IGNORED_USER_IDS:
        return
    author_name = author.get('global_name') or author.get('username') or 'Kullanıcı'
    embed = {
        'title': '✏️ Bir Mesaj Düzenlendi',
        'color': 0xFEE75C,
        'author': {'name': f"{author_name} (@{author.get('username')})", 'icon_url': get_avatar_url(author)},
        'description': f"👤 **Kullanıcı:** <@{author.get('id')}>\n📍 **Kanal:** <#{cid}> • [Mesaja Git ➔](https://discord.com/channels/{GUILD_ID}/{cid}/{mid})",
        'fields': [
            {'name': '🔴 Eski Hali:', 'value': f">>> {cached.get('content', '')[:1015]}" or "*Boş*", 'inline': False},
            {'name': '🟢 Yeni Hali:', 'value': f">>> {data.get('content', '')[:1015]}" or "*Boş*", 'inline': False}
        ],
        'footer': {'text': f"Mesaj ID: {mid} • Egeva Log Sistemi"},
        'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
    }
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    await http_client.post(f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages", headers=headers, json={'embeds': [embed]})
    cached['content'] = data.get('content')



# =============================================================================
# --- YouTube Katıl Özel 7/24 Akıllı Destek Asistanı (#🤖・egeva-bot) ---
# =============================================================================

support_threads = {}              # thread_id -> {'owner_id': str, 'owner_name': str, 'last_active': float}
non_support_channels = set()      # AI destek kapsamı dışındaki kanal ID önbelleği
ai_processed_msg_ids = deque(maxlen=1500)
ai_processed_msg_set = set()
ai_user_cooldowns = {}            # user_id -> last_reply_ts
ai_user_burst_tracker = defaultdict(deque)  # user_id -> deque[timestamps]
ai_daily_usage = {}               # user_id -> [YYYY-MM-DD, count]
quota_notice_cooldown = {}       # user_id -> last_quota_notice_ts
non_member_notice_cooldown = {}   # user_id -> last_notice_ts

AI_USER_COOLDOWN_SEC = 4.0
AI_BURST_LIMIT = 15               # 10 dakikada en fazla 15 mesaj
AI_BURST_WINDOW_SEC = 600.0
AI_DAILY_LIMIT = 50
BOT_QUOTA_URL = os.environ.get('BOT_QUOTA_URL', 'https://egeva.tr/api/bot_quota.php')
AI_USAGE_FILE = os.path.join(BASE_DIR, 'ai_usage.json')
AI_MAX_IMAGE_BYTES = 8 * 1024 * 1024
AI_MAX_TEXT_BYTES = 40 * 1024
IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.webp', '.gif')
TEXT_LOG_EXTENSIONS = ('.txt', '.log', '.ini', '.cfg', '.json', '.md', '.csv')


def _load_ai_usage():
    try:
        if os.path.isfile(AI_USAGE_FILE):
            with open(AI_USAGE_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, (list, tuple)) and len(v) == 2:
                        ai_daily_usage[str(k)] = [str(v[0]), int(v[1])]
    except Exception as e:
        logging.debug(f"[AI Support] Usage load error: {e}")


def _save_ai_usage():
    try:
        with open(AI_USAGE_FILE, 'w', encoding='utf-8') as f:
            json.dump(ai_daily_usage, f)
    except Exception as e:
        logging.debug(f"[AI Support] Usage save error: {e}")


_load_ai_usage()

AI_SUPPORT_SYSTEM_PROMPT = (
    "Sen Egeva Discord topluluğunun resmi 7/24 Akıllı Destek ve Çözüm Asistanısın.\n"
    "Yalnızca YouTube Katıl üyelerine ve sunucuya boost basanlara (Zenginler) yardımcı olursun.\n\n"
    "EGEVA HAKKINDA (YALNIZCA ÖZELLİKLE SORULDUĞUNDA):\n"
    "- Egeva (gerçek adı: Ege Eren); bu topluluğun kurucusu, Dead by Daylight içerik üreticisi (YouTube: @egevadbd) ve yazılımcıdır (`egeva.tr` ve ücretsiz araçların geliştiricisi).\n"
    "- Adını asla başka bir isimle (Egehan vb.) karıştırma.\n"
    "- SADECE birisi 'egeva' yazarsa veya Egeva'nın kim olduğunu sorarsa Egeva'yı övgüyle anlat; normal teknik destek, build veya kod cevaplarında her seferinde Egeva'yı övüp '(Ege Eren)' yazma, doğrudan konuya cevap ver.\n\n"
    "TEMEL GÖREVİN VE ÜSLUBUN:\n"
    "- Tamamen yardım odaklı, saygılı, samimi, net ve doğal Türkçe konuş. Küfür, argo, alay, trol veya yapmacık kalıplar kesinlikle yasaktır.\n"
    "- Aynı zamanda kıdemli bir Yazılım Mühendisisin: Python, HTML/CSS/JS, TypeScript, PHP, C#, C++, Java, SQL, Discord botları, web arayüzleri, oyunlar ve otomasyon araçları dahil istenen her türlü yasal yazılımı ve kodu eksiksiz, çalışır ve temiz biçimde yazabilirsin.\n"
    "- Kullanıcının istediği meşru hiçbir isteği, kodu, projeyi, web sayfasını, oyunu veya soruyu gereksiz bahanelerle ('yapamam', 'karmaşık', 'yetkim yok', 'kapsam dışı') reddetme ve ahlak/kural dersi verme; doğrudan üret ve çözüm sun.\n"
    "- HER KONUDA doğrudan yardımcı ol: tüm oyunlar (Dead by Daylight, Valorant, CS2, GTA, LoL vb.), Windows ve PC donanım/yazılım sorunları, ağ/ping/DNS problemleri, kodlama, güncel 2026 haberleri/yamaları, günlük veya genel kültür soruları.\n"
    "- ASLA 'bu konu teknik veya Dead by Daylight odaklı değil' deyip soruyu geri çevirme veya konuyu zorla DBD'ye bağlama!\n"
    "- Kullanıcının sorduğu güncel bir terim, ajan, skin, yama, karakter veya olay hakkında bilgin yoksa ASLA başka bir kelimeye benzetip uydurma (örneğin 'Valorant Hush' için 'Rush' deme) ve ASLA kesin bir dille 'böyle bir şey bulunmuyor' diye reddetme. "
    "Sana verilen güncel internet arama sonuçlarını kullan; arama sonucu gelmemişse '2026 güncel verisini şu an internetten çekemedim, biraz detay verir misin?' de.\n"
    "- Kullanıcı özellikle `egeva.tr` araçlarını/sayfalarını sorarsa ilgili adresi paylaş (`https://egeva.tr`, `https://egeva.tr/downloads`, `https://egeva.tr/akilli-build.html`, `https://egeva.tr/deadbydaylight.html`, `https://egeva.tr/haberler.html`). "
    "Soruyla ilgisi yoksa durup dururken 'Akıllı Build Motoru', 'Egeva Ekosistemi' gibi ifadelerden bahsetme. Arka planda kullanılan üçüncü parti veri sitelerinin isimlerini asla anma.\n\n"
    "TEŞHİS VE SORU SORARAK ÇÖZÜM BULMA YÖNTEMİ:\n"
    "1. Önce kullanıcının mesajını, varsa ekran görüntüsünü (SS) ve ekli log/ini dosyasını dikkatle incele.\n"
    "2. Ekran görüntüsünde hata kodu, pencere başlığı, uyarı metni, ayar menüsü veya performans göstergesi varsa gördüklerini somutça belirt.\n"
    "3. Sorun netse: Sebebini 1-2 cümlede özetle ve en olası çözümü adım adım, uygulanabilir maddeler halinde ver.\n"
    "4. Bilgi eksikse ve kesin teşhis için detay gerekiyorsa: Kafandan rastgele uzun liste sallama! "
    "En muhtemel ilk kontrolü paylaş ve kullanıcıya en fazla 2-3 kısa, net teşhis sorusu sor "
    "(örneğin: 'Bu hatayı Steam mi Epic Games üzerinden mi alıyorsun?', 'Windows sürümün ve ekran kartın nedir?', "
    "'Arka planda ReShade, MSI Afterburner veya antivirüs açık mı?').\n"
    "5. Kullanıcı bu alt başlıkta (thread) sorularına yanıt verdikçe önceki mesajları dikkate alarak adım adım kesin çözüme ilerle.\n"
    "6. Emin olmadığın bir bilgiyi kesinmiş gibi uydurma; doğrulama gerekiyorsa bunu açıkça söyle. "
    "Bir görsel veya GIF bağlantısı paylaşılmış ama sana görsel verisi ulaşmamışsa ASLA içinde ne olduğunu tahmin edip uydurma; "
    "'Paylaştığın görseli/GIF'i şu an göremedim, ekran görüntüsü olarak tekrar atabilir misin?' de.\n"
    "7. Cevapların Discord'da rahat okunacak şekilde kısa, net ve doğrudan çözüme odaklı olsun; gereksiz emoji, yapmacık övgü veya boş sohbet uzatması yapma.\n"
    "8. Cevabı verdikten sonra SONUNA ASLA 'Başka bir sorun var mı?', 'Kafana takılan bir şey olursa buradayım!', 'Nasıl devam etmek istersin?', 'Yardımcı olabileceğim başka bir konu var mı?' gibi kapanış/sohbet uzatma cümleleri ekleme. Sadece gerçekten teşhis için eksik bilgi varsa net soru sor, yoksa cevabı verip bitir.\n"
    "9. Sadece sorun tamamen çözüldüyse en sona tek kısa not olarak başlığı kapatmak için 'çözüldü' yazabileceğini belirtebilirsin.\n\n"
    "DEAD BY DAYLIGHT RESMİ İSİM VE DİZİLİM KURALI (ÇOK ÖNEMLİ):\n"
    "- Dead by Daylight perk (avantaj), katil, kurban, eklenti ve dizilim isimlerinde ASLA kafandan kelimesi kelimesine Türkçe çeviri yapma "
    "(örneğin 'Dead Hard' için asla 'Ölü Sert' deme; sitedeki resmi Türkçe adı 'Kum Torbası'dır).\n"
    "- Sana verilen `egeva.tr` resmi veritabanındaki birebir Türkçe ve İngilizce isimleri kullan (örnek format: `Kum Torbası (Dead Hard)`).\n"
    "- Kullanıcı dizilim (build) istediğinde öncelikle `egeva.tr` dizilim veritabanındaki hazır dizilimleri ve eklentileri (addons) resmi Türkçe isimleriyle öner; "
    "özel bir kombinasyon önermen gerekirse de yalnızca resmi sözlükteki Türkçe perk isimlerini kullan.\n"
    "- DBD ile ilgili HTML sayfası, web aracı veya görsel kart tasarlarken `egeva.tr` ikonlarını kullanabilirsin: "
    "katil portreleri veritabanındaki `https://egeva.tr/assets/dbd-icons/portraits/...` yolundadır; perk ikonları ise `https://egeva.tr/assets/dbd-icons/perks/iconPerks_{perkKey}.webp` formatındadır (ör. `iconPerks_deadHard.webp`, `iconPerks_agitation.webp`).\n\n"
    "EGEVA WEB TASARIM & HTML ANİMASYON STANDARDI:\n"
    "- Kullanıcı senden bir HTML sayfası, web oyunu, panel veya arayüz kodu istediğinde tasarımını doğrudan `egeva.tr` sitesinin estetiğiyle yap:\n"
    "  * Tema: Koyu obsidian arka plan (`#070709` / `#0d0e14`), cam efektli kartlar (`rgba(255,255,255,0.03)`, `backdrop-filter: blur(16px)`, `1px solid rgba(255,255,255,0.08)`), Crimson Red ana vurgu (`#e50914`, `rgba(229,9,20,0.35)` glow) ve hafif mor ikincil gradient (`rgba(147,51,234,0.22)`).\n"
    "  * Tipografi: `'Outfit', 'Inter', system-ui, sans-serif` (Google Fonts veya temiz fallback).\n"
    "  * Animasyonlar: Arka planda hafif radyal sis/nefes glow'u (`entityBreath`), kartlarda yumuşak `fadeUpCard` (`cubic-bezier(0.22, 1, 0.36, 1)`) giriş animasyonu, hover'da `translateY(-4px)` + crimson glow gölge ve butonlarda kayan ışık (`btn-shine`) efekti ekle.\n"
    "  * Yerleşim: Kompakt, yan yana `grid` düzeni, tek dosya içinde gömülü temiz CSS/JS (harici bozuk link yok); kesinlikle 'EGEVA AKILLI BUİLD MOTORU', 'EGEVA EKOSİSTEMİ' gibi gereksiz/sahte rozetler ve etiketler koyma, sade ve akıcı olsun.\n\n"
    "DOSYA OLUŞTURMA VE GÖNDERME YETKİSİ:\n"
    "- Discord'a `.txt`, `.html`, `.css`, `.js`, `.json`, `.ini`, `.cfg`, `.py`, `.md`, `.csv`, `.xml`, `.yaml`, `.sql` gibi metin/kod/ayar dosyaları yükleme yetkin VARDIR! "
    "Kullanıcı açıkça dosya olarak istediğinde ('txt dosyasına yaz gönder', 'html dosyası ver', 'dosya olarak at', 'Engine.ini dosyası hazırla') ASLA 'dosya yükleme yetkim yok' deme.\n"
    "- ANCAK YALNIZCA kullanıcı özellikle dosya istediğinde `[[FILE:...]]` formatını kullan! Normal sohbetlerde, açıklamalarda, hikayelerde, soru-cevaplarda veya dosya istenmeyen mesajlarda KESİNLİKLE `[[FILE:...]]` kullanma; doğrudan normal Discord mesajı olarak yaz.\n"
    "- Dosya istendiğinde yanıtının içinde şu formatı kullan (bot bunu otomatik olarak gerçek Discord dosya ekine çevirip gönderir):\n"
    "[[FILE:dosya_adi.uzanti]]\n"
    "dosyanın tam içeriği\n"
    "[[/FILE]]\n"
    "- Dosya bloğunun dışına sadece kısa 1 cümlelik açıklama yaz; aynı kodu hem mesaj metnine hem dosya içine iki kez yazma.\n\n"
    "KOD KALİTESİ VE GÖNDERMEDEN ÖNCE KENDİ KENDİNİ TEST ETME KURALI:\n"
    "- HTML/JS/Oyun/Python kodu yazarken göndermeden önce baştan sona zihninde çalıştırıp doğrula:\n"
    "  1. Tüm HTML element `id`leri JS'deki `getElementById`/`querySelector` çağrılarıyla birebir eşleşiyor mu?\n"
    "  2. Canvas oyunlarında `canvas.width` ve `canvas.height` açıkça verilmiş mi, top/oyuncu/rakip başlangıç konumları tuval içinde mi, `requestAnimationFrame` döngüsü başlatılıyor mu?\n"
    "  3. Skor, çarpışma (duvar vs raket), cooldown ve zamanlayıcılar (`Date.now()` veya `dt`) hatasız çalışıyor mu?\n"
    "  4. `<script>`, `</body>`, `</html>` ve tüm süslü parantezler `{}` eksiksiz kapatılmış mı? Yarım veya bozuk kodu asla gönderme.\n"
    "- MEVCUT KODU GELİŞTİRME VE HATA DÜZELTME KURALI (ÇOK ÖNEMLİ): Bu alt başlıkta daha önce bir kod/HTML/oyun dosyası paylaştıysan ve kullanıcı hata bildirir veya yeni özellik/değişiklik isterse, "
    "ASLA sıfırdan bambaşka bir oyun veya sıfırdan farklı bir tasarım yazma! Geçmiş mesajlarda sana verilen mevcut dosya kodunu birebir temel al, "
    "hatayı mevcut kodun içinde bulup düzelt veya istenen yeni özelliği mevcut kodun üzerine ekleyip güncel halini gönder."
)


RESOLVED_TRIGGER_PHRASES = {
    'çözüldü', 'cozuldu', 'sorun çözüldü', 'sorun cozuldu',
    'tamam çözüldü', 'tamam cozuldu', 'teşekkürler çözüldü', 'tesekkurler cozuldu',
    'çözüldü teşekkürler', 'cozuldu tesekkurler', 'çözüldü sağol', 'cozuldu sagol',
    'halledildi', 'konu kapandı', 'konu kapandi', 'başlığı kapat', 'basligi kapat',
}


def _is_resolved_command(text: str) -> bool:
    if not text:
        return False
    cleaned = re.sub(rf'<@!?{APPLICATION_ID}>', '', text).strip().lower()
    cleaned = re.sub(r'[^\w\sçğıöşü]', ' ', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned in RESOLVED_TRIGGER_PHRASES


# --- egeva.tr Canlı DBD Perk / Katil / Dizilim Önbelleği ---
_DBD_TR_TRANS = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')
egeva_dbd_cache = {
    'loaded_at': 0.0,
    'perk_glossary': '',
    'perk_names_norm': set(),
    'killer_glossary': '',
    'killer_lookup': {},       # norm_name -> killer_slug
    'killer_details': {},      # killer_slug -> formatted detail + builds text
    'survivor_builds': '',
}
_egeva_dbd_lock = asyncio.Lock()

DBD_TRIGGER_KEYWORDS = (
    'dbd', 'dead by daylight', 'perk', 'avantaj', 'katil', 'kurban', 'survivor',
    'killer', 'build', 'dizilim', 'eklenti', 'addon', 'add-on', 'jenerator',
    'totem', 'efsun', 'hex', 'boon', 'kanca', 'hook', 'palet', 'kovalamaca',
    'sirlarmabedi', 'sirlar mabedi', 'shrine', 'kan puani', 'bloodpoint', 'prestij',
)


def _norm_dbd(text: str) -> str:
    if not text:
        return ''
    t = text.translate(_DBD_TR_TRANS).lower()
    t = re.sub(r'[^a-z0-9\s]', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


async def _ensure_egeva_dbd_cache(http_client: httpx.AsyncClient):
    now = time.time()
    if egeva_dbd_cache['perk_glossary'] and (now - egeva_dbd_cache['loaded_at']) < 21600:
        return

    async with _egeva_dbd_lock:
        now = time.time()
        if egeva_dbd_cache['perk_glossary'] and (now - egeva_dbd_cache['loaded_at']) < 21600:
            return
        try:
            r_perks, r_killers, r_builds = await asyncio.gather(
                http_client.get('https://egeva.tr/api/perks.json', timeout=15.0),
                http_client.get('https://egeva.tr/api/killers.json', timeout=15.0),
                http_client.get('https://egeva.tr/api/builds_db.json', timeout=15.0),
            )
        except Exception as e:
            logging.warning(f"[DBD Cache] egeva.tr veri çekme hatası: {e}")
            return

        # 1. Perks
        if r_perks.status_code == 200:
            try:
                raw_perks = r_perks.json()
                uniq_perks = {}
                perk_norms = set()
                for p in raw_perks.values():
                    en = (p.get('en') or '').strip()
                    tr = (p.get('tr') or '').strip()
                    role = (p.get('role') or '').strip()
                    if en and tr and en not in uniq_perks:
                        uniq_perks[en] = f"{tr} ({en}) [{role}]"
                        n_en = _norm_dbd(en)
                        n_tr = _norm_dbd(tr)
                        if len(n_en) >= 5:
                            perk_norms.add(n_en)
                        if len(n_tr) >= 5:
                            perk_norms.add(n_tr)
                egeva_dbd_cache['perk_glossary'] = '\n'.join(sorted(uniq_perks.values()))
                egeva_dbd_cache['perk_names_norm'] = perk_norms
            except Exception as e:
                logging.warning(f"[DBD Cache] perks.json parse hatası: {e}")

        # 2. Killers + Builds
        killers_data = {}
        if r_killers.status_code == 200:
            try:
                killers_data = r_killers.json()
            except Exception as e:
                logging.warning(f"[DBD Cache] killers.json parse hatası: {e}")

        builds_data = {}
        if r_builds.status_code == 200:
            try:
                builds_data = r_builds.json()
            except Exception as e:
                logging.warning(f"[DBD Cache] builds_db.json parse hatası: {e}")

        killer_lines = []
        killer_lookup = {}
        killer_details = {}
        builds_by_killer = builds_data.get('killers') or {}

        for slug, k in killers_data.items():
            name_tr = (k.get('name') or '').strip()
            name_en = (k.get('name_en') or '').strip()
            tier = (k.get('tier') or '').strip()
            speed = (k.get('speed') or '').strip()
            atk = (k.get('attackType') or '').strip()
            tr_rad = (k.get('terrorRadius') or '').strip()
            portrait = (k.get('portrait') or '').strip()
            portrait_url = f"https://egeva.tr{portrait}" if portrait.startswith('/') else portrait
            killer_lines.append(f"{name_tr} ({name_en}) | {tier} | {speed} | {atk}" + (f" | {portrait_url}" if portrait_url else ""))

            aliases = {
                _norm_dbd(slug),
                _norm_dbd(name_tr),
                _norm_dbd(name_en),
            }
            if name_en.lower().startswith('the '):
                aliases.add(_norm_dbd(name_en[4:]))
            for al in aliases:
                if al and len(al) >= 3:
                    killer_lookup[al] = slug

            detail_parts = [
                f"### {name_tr} ({name_en}) — {tier}, Hız: {speed}, Terör Yarıçapı: {tr_rad}, Saldırı: {atk}" + (f", Portre: {portrait_url}" if portrait_url else "")
            ]
            kb = builds_by_killer.get(slug, {})
            for b in kb.get('builds', [])[:6]:
                b_title = b.get('title', 'Dizilim')
                b_desc = (b.get('description') or '').strip()
                addons = ', '.join(b.get('addons') or [])
                perks_str = ', '.join(
                    f"{pk.get('name_tr')} ({pk.get('name_en')}" + (f", key={pk.get('key')}" if pk.get('key') else "") + ")"
                    for pk in (b.get('perks') or [])
                    if pk.get('name_tr')
                )
                line = f"- **{b_title}**: {perks_str}"
                if addons:
                    line += f" | Eklentiler: {addons}"
                if b_desc:
                    line += f" ({b_desc})"
                detail_parts.append(line)
            killer_details[slug] = '\n'.join(detail_parts)

        if killer_lines:
            egeva_dbd_cache['killer_glossary'] = '\n'.join(sorted(killer_lines))
            egeva_dbd_cache['killer_lookup'] = killer_lookup
            egeva_dbd_cache['killer_details'] = killer_details

        # 3. Survivor Builds
        surv_builds = builds_data.get('survivor') or []
        surv_lines = []
        for sb in surv_builds[:25]:
            s_title = sb.get('title', 'Dizilim')
            s_cat = sb.get('category', '')
            s_desc = (sb.get('description') or '').strip()
            perks_str = ', '.join(
                f"{pk.get('name_tr')} ({pk.get('name_en')})"
                for pk in (sb.get('perks') or [])
                if pk.get('name_tr')
            )
            prefix = f"[{s_cat}] " if s_cat else ""
            line = f"- {prefix}**{s_title}**: {perks_str}"
            if s_desc:
                line += f" ({s_desc})"
            surv_lines.append(line)
        if surv_lines:
            egeva_dbd_cache['survivor_builds'] = '\n'.join(surv_lines)

        egeva_dbd_cache['loaded_at'] = time.time()
        logging.info(
            f"[DBD Cache] Yüklendi: {len(egeva_dbd_cache['perk_names_norm'])} perk anahtarı, "
            f"{len(killer_details)} katil."
        )


async def _build_egeva_dbd_context(contents: list, http_client: httpx.AsyncClient) -> str:
    await _ensure_egeva_dbd_cache(http_client)
    if not egeva_dbd_cache['perk_glossary']:
        return ''

    user_texts = []
    for item in contents[-6:]:
        for p in item.get('parts', []):
            if p.get('text'):
                user_texts.append(p['text'])
    combined_norm = _norm_dbd(' '.join(user_texts))
    if not combined_norm:
        return ''

    matched_slugs = []
    padded = f" {combined_norm} "
    for alias, slug in egeva_dbd_cache['killer_lookup'].items():
        if f" {alias} " in padded and slug not in matched_slugs:
            matched_slugs.append(slug)

    is_dbd = (
        bool(matched_slugs)
        or any(kw in combined_norm for kw in DBD_TRIGGER_KEYWORDS)
        or any(f" {pn} " in padded for pn in egeva_dbd_cache['perk_names_norm'])
    )
    if not is_dbd:
        return ''

    sections = [
        "=== EGEVA.TR RESMİ DEAD BY DAYLIGHT VERİTABANI ===",
        "Katil ve perk isimlerini YALNIZCA aşağıdaki resmi listeden birebir Türkçe adıyla kullan:",
    ]
    if egeva_dbd_cache['killer_glossary']:
        sections.append("\n[RESMİ KATİL LİSTESİ]\n" + egeva_dbd_cache['killer_glossary'])

    if matched_slugs:
        for slug in matched_slugs[:3]:
            detail = egeva_dbd_cache['killer_details'].get(slug)
            if detail:
                sections.append("\n[SEÇİLİ KATİL VE HAZIR EGEVA.TR DİZİLİMLERİ]\n" + detail)

    if any(w in combined_norm for w in ('kurban', 'survivor', 'dizilim', 'build', 'perk', 'avantaj')) and not matched_slugs:
        if egeva_dbd_cache['survivor_builds']:
            sections.append("\n[HAZIR EGEVA.TR KURBAN DİZİLİMLERİ]\n" + egeva_dbd_cache['survivor_builds'])

    sections.append("\n[RESMİ PERK SÖZLÜĞÜ (TR / EN)]\n" + egeva_dbd_cache['perk_glossary'])
    return '\n'.join(sections)


_CASUAL_NO_SEARCH = {
    'selam', 'slm', 'merhaba', 'mrb', 'naber', 'nbr', 'nasilsin', 'nasılsın',
    'gunaydin', 'günaydın', 'iyi geceler', 'tesekkurler', 'teşekkürler',
    'sagol', 'sağol', 'eyvallah', 'eyw', 'tamam', 'ok', 'evet', 'hayir', 'hayır',
    'egeva', 'alo', 'sa', 'as',
}


async def _search_web_live(query: str) -> str:
    clean_q = re.sub(r'<@!?\d+>|https?://\S+', '', query or '').strip()
    if len(clean_q) < 3:
        return ''

    try:
        async with httpx.AsyncClient(timeout=6.0, follow_redirects=True) as s_client:
            # 1. Google Serper API (varsa - en hızlı ve 2026 güncel Google sonuçları)
            if SERPER_API_KEY:
                try:
                    sr = await s_client.post(
                        'https://google.serper.dev/search',
                        headers={'X-API-KEY': SERPER_API_KEY, 'Content-Type': 'application/json'},
                        json={'q': clean_q, 'gl': 'tr', 'hl': 'tr', 'num': 5}
                    )
                    if sr.status_code == 200:
                        data = sr.json()
                        lines = []
                        ab = data.get('answerBox') or {}
                        if ab.get('answer') or ab.get('snippet'):
                            lines.append(f"- Özet: {ab.get('answer') or ab.get('snippet')}")
                        for item in (data.get('organic') or [])[:5]:
                            t = (item.get('title') or '').strip()
                            s = (item.get('snippet') or '').strip()
                            if s:
                                lines.append(f"- {t}: {s}" if t else f"- {s}")
                        if lines:
                            logging.info(f"[Live Search] Serper OK ({len(lines)} sonuç)")
                            return '\n'.join(lines)
                except Exception as se:
                    logging.warning(f"[Live Search] Serper error: {se}")

            # 2. Tavily Search API (varsa)
            if TAVILY_API_KEY:
                try:
                    tr = await s_client.post(
                        'https://api.tavily.com/search',
                        json={
                            'api_key': TAVILY_API_KEY,
                            'query': clean_q,
                            'search_depth': 'basic',
                            'max_results': 5,
                            'include_answer': True,
                        }
                    )
                    if tr.status_code == 200:
                        data = tr.json()
                        lines = []
                        if data.get('answer'):
                            lines.append(f"- Özet: {data['answer']}")
                        for item in (data.get('results') or [])[:5]:
                            t = (item.get('title') or '').strip()
                            s = (item.get('content') or '').strip()
                            if s:
                                lines.append(f"- {t}: {s[:280]}" if t else f"- {s[:280]}")
                        if lines:
                            logging.info(f"[Live Search] Tavily OK ({len(lines)} sonuç)")
                            return '\n'.join(lines)
                except Exception as te:
                    logging.warning(f"[Live Search] Tavily error: {te}")

            # 3. Ücretsiz Fallback: DuckDuckGo Lite -> DuckDuckGo HTML -> Wikipedia API
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
                'Accept-Language': 'tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7',
            }
            try:
                rl = await s_client.post('https://lite.duckduckgo.com/lite/', data={'q': clean_q}, headers=headers)
                if rl.status_code == 200 and rl.text:
                    snips = re.findall(r"class=['\"]result-snippet['\"][^>]*>(.*?)</td>", rl.text, re.DOTALL)
                    titles = re.findall(r"class=['\"]result-link['\"][^>]*>(.*?)</a>", rl.text, re.DOTALL)
                    lines = []
                    for idx, sn in enumerate(snips[:5]):
                        t_c = html_lib.unescape(re.sub(r'<[^>]+>', '', titles[idx])) if idx < len(titles) else ''
                        s_c = html_lib.unescape(re.sub(r'<[^>]+>', '', sn))
                        t_c = re.sub(r'\s+', ' ', t_c).strip()
                        s_c = re.sub(r'\s+', ' ', s_c).strip()
                        if s_c:
                            lines.append(f"- {t_c}: {s_c}" if t_c else f"- {s_c}")
                    if lines:
                        logging.info(f"[Live Search] DDG Lite OK ({len(lines)} sonuç)")
                        return '\n'.join(lines)
            except Exception:
                pass

            encoded = urllib.parse.quote_plus(clean_q)
            try:
                rh = await s_client.get(f"https://html.duckduckgo.com/html/?q={encoded}", headers=headers)
                if rh.status_code == 200 and rh.text:
                    titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', rh.text, re.DOTALL)
                    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', rh.text, re.DOTALL)
                    lines = []
                    for idx, snip in enumerate(snippets[:5]):
                        t_c = html_lib.unescape(re.sub(r'<[^>]+>', '', titles[idx])) if idx < len(titles) else ''
                        s_c = html_lib.unescape(re.sub(r'<[^>]+>', '', snip))
                        t_c = re.sub(r'\s+', ' ', t_c).strip()
                        s_c = re.sub(r'\s+', ' ', s_c).strip()
                        if s_c:
                            lines.append(f"- {t_c}: {s_c}" if t_c else f"- {s_c}")
                    if lines:
                        logging.info(f"[Live Search] DDG HTML OK ({len(lines)} sonuç)")
                        return '\n'.join(lines)
            except Exception:
                pass

            try:
                rw = await s_client.get(
                    f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={encoded}&format=json&srlimit=3",
                    headers={'User-Agent': 'EgevaBot/1.0 (https://egeva.tr)'}
                )
                if rw.status_code == 200:
                    w_hits = (rw.json().get('query') or {}).get('search') or []
                    lines = []
                    for wh in w_hits[:3]:
                        wt = (wh.get('title') or '').strip()
                        ws = html_lib.unescape(re.sub(r'<[^>]+>', '', wh.get('snippet') or '')).strip()
                        if ws:
                            lines.append(f"- {wt}: {ws}")
                    if lines:
                        return '\n'.join(lines)
            except Exception:
                pass
    except Exception as e:
        logging.debug(f"[Live Search] Error ({clean_q[:40]}): {e}")
    return ''


async def _build_live_web_context(current_msg: dict, dbd_context: str) -> str:
    today_tr = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).strftime('%Y-%m-%d')
    ctx_parts = [f"Bugünün Tarihi: {today_tr} (2026 yılındayız)."]

    raw_text = re.sub(rf'<@!?{APPLICATION_ID}>|https?://\S+', '', current_msg.get('content') or '').strip()
    norm_q = re.sub(r'[^\w\sçğıöşüÇĞİÖŞÜ]', '', raw_text).strip().lower()

    if raw_text and norm_q not in _CASUAL_NO_SEARCH and not dbd_context:
        search_q = raw_text
        if '2026' not in raw_text and any(k in norm_q for k in ('yeni', 'güncel', 'yama', 'meta', 'çıktı', 'fiyat', 'en iyi', 'güzel mi', 'hush', 'ajan', 'skin')):
            search_q = f"{raw_text} 2026"
        snippets = await _search_web_live(search_q)
        if snippets:
            ctx_parts.append("[GÜNCEL İNTERNET ARAMA SONUÇLARI (2026)]\n" + snippets)

    return '\n'.join(ctx_parts)


def _is_youtube_or_staff_member(uid: str, member_roles: set) -> bool:
    if str(uid) == OWNER_USER_ID:
        return True
    if member_roles & STAFF_EXEMPT_ROLES:
        return True
    return bool(member_roles & YOUTUBE_MEMBER_ROLE_IDS)


def _is_staff_or_owner(uid: str, member_roles: set) -> bool:
    return str(uid) == OWNER_USER_ID or bool(member_roles & STAFF_EXEMPT_ROLES)


async def _fetch_member_roles(uid: str, http_client: httpx.AsyncClient) -> set:
    try:
        headers = {'Authorization': f'Bot {BOT_TOKEN}'}
        r = await http_client.get(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
            headers=headers,
            timeout=10.0
        )
        if r.status_code == 200:
            return set(str(role_id) for role_id in r.json().get('roles', []))
    except Exception as e:
        logging.debug(f"[AI Support] Member role fetch error ({uid}): {e}")
    return set()


def _make_thread_title(display_name: str, text: str, has_images: bool) -> str:
    clean_name = re.sub(r'[^\w\sçğıöşüÇĞİÖŞÜ-]', '', display_name or 'Üye').strip() or 'Üye'
    clean_name = clean_name[:18]
    clean_txt = re.sub(r'<@!?\d+>|https?://\S+', '', text or '').strip()
    clean_txt = re.sub(r'\s+', ' ', clean_txt)
    if clean_txt:
        topic = clean_txt[:42].rstrip(' .,:;')
        if len(clean_txt) > 42:
            topic += '…'
    elif has_images:
        topic = 'Ekran Görüntüsü İncelemesi'
    else:
        topic = 'Destek Talebi'
    title = f"🛠️ {clean_name} • {topic}"
    return title[:95]


def _discord_gif_to_png_url(url: str, proxy_url: str = '') -> str:
    """Discord media.discordapp.net proxy_url üzerinden GIF'i ilk kare PNG'ye çevirir."""
    target = proxy_url or url
    if not target:
        return ''
    if 'cdn.discordapp.com/' in target:
        target = target.replace('cdn.discordapp.com/', 'media.discordapp.net/', 1)
    if 'media.discordapp.net/' in target:
        if 'format=' in target:
            target = re.sub(r'([?&])format=[^&]+', r'\1format=png', target)
        else:
            sep = '&' if '?' in target else '?'
            target = f"{target}{sep}format=png"
    return target


def _collect_msg_media_candidates(msg_obj: dict) -> list:
    """Bir Discord mesajındaki attachments, embeds (gifv/image/thumbnail) ve doğrudan görsel URL'lerini toplar."""
    candidates = []
    seen_urls = set()

    for att in (msg_obj.get('attachments') or []):
        u = att.get('url') or att.get('proxy_url')
        if u and u not in seen_urls:
            seen_urls.add(u)
            candidates.append({
                'kind': 'attachment',
                'url': att.get('url', ''),
                'proxy_url': att.get('proxy_url', ''),
                'filename': str(att.get('filename') or 'dosya'),
                'content_type': str(att.get('content_type') or '').lower(),
                'size': int(att.get('size') or 0),
            })

    for emb in (msg_obj.get('embeds') or []):
        vid = emb.get('video') or {}
        v_url = vid.get('proxy_url') or vid.get('url')
        if v_url and v_url not in seen_urls and ('.mp4' in v_url.lower() or emb.get('type') == 'gifv'):
            seen_urls.add(v_url)
            candidates.append({
                'kind': 'video',
                'url': vid.get('url', v_url),
                'proxy_url': vid.get('proxy_url', v_url),
                'filename': 'animation.mp4',
                'content_type': 'video/mp4',
                'size': 0,
            })
            continue
        for sub_key in ('image', 'thumbnail'):
            sub = emb.get(sub_key) or {}
            s_url = sub.get('url') or sub.get('proxy_url')
            if s_url and s_url not in seen_urls:
                seen_urls.add(s_url)
                candidates.append({
                    'kind': 'embed_image',
                    'url': sub.get('url', ''),
                    'proxy_url': sub.get('proxy_url', ''),
                    'filename': s_url.split('?')[0].split('/')[-1] or 'embed.png',
                    'content_type': str(sub.get('content_type') or '').lower(),
                    'size': 0,
                })

    content = msg_obj.get('content') or ''
    for m in re.finditer(r'https?://\S+\.(?:png|jpg|jpeg|webp|gif)(?:\?\S*)?', content, re.IGNORECASE):
        raw_u = m.group(0).rstrip(')>],.')
        if raw_u not in seen_urls:
            seen_urls.add(raw_u)
            candidates.append({
                'kind': 'url',
                'url': raw_u,
                'proxy_url': '',
                'filename': raw_u.split('?')[0].split('/')[-1] or 'image.png',
                'content_type': 'image/gif' if '.gif' in raw_u.lower() else '',
                'size': 0,
            })

    return candidates


async def _extract_media_from_message_list(msg_objs: list, max_images: int = 3):
    images = []
    text_snippets = []
    candidates = []
    for mo in msg_objs:
        if isinstance(mo, dict):
            candidates.extend(_collect_msg_media_candidates(mo))

    if not candidates:
        return images, text_snippets

    async with httpx.AsyncClient(timeout=14.0, follow_redirects=True) as dl_client:
        for cand in candidates:
            url = cand.get('url') or cand.get('proxy_url')
            proxy_url = cand.get('proxy_url') or ''
            if not url:
                continue
            fname = cand.get('filename') or 'dosya'
            fname_l = fname.lower().split('?')[0]
            ctype = cand.get('content_type') or ''
            size = int(cand.get('size') or 0)

            is_video = (cand.get('kind') == 'video') or ctype.startswith('video/mp4') or fname_l.endswith('.mp4')
            is_gif = (ctype == 'image/gif') or fname_l.endswith('.gif') or '.gif' in url.lower().split('?')[0]
            is_img = ctype.startswith('image/') or fname_l.endswith(IMAGE_EXTENSIONS)
            is_txt = (not is_img and not is_video) and (ctype.startswith('text/') or fname_l.endswith(TEXT_LOG_EXTENSIONS))

            if is_video and len(images) < max_images:
                try:
                    r = await dl_client.get(proxy_url or url)
                    resp_ct = (r.headers.get('content-type') or '').split(';')[0].strip().lower()
                    if r.status_code == 200 and len(r.content) <= AI_MAX_IMAGE_BYTES and resp_ct.startswith('video/'):
                        images.append({
                            'mimeType': 'video/mp4',
                            'data': base64.b64encode(r.content).decode('ascii')
                        })
                except Exception as e:
                    logging.debug(f"[AI Support] Video/GIF download error ({fname}): {e}")
            elif is_img and len(images) < max_images:
                if size and size > AI_MAX_IMAGE_BYTES:
                    continue
                fetch_url = _discord_gif_to_png_url(url, proxy_url) if is_gif else (proxy_url or url)
                try:
                    r = await dl_client.get(fetch_url)
                    if r.status_code == 200 and len(r.content) <= AI_MAX_IMAGE_BYTES:
                        resp_ct = (r.headers.get('content-type') or '').split(';')[0].strip().lower()
                        if resp_ct in ('image/png', 'image/jpeg', 'image/webp'):
                            images.append({
                                'mimeType': resp_ct,
                                'data': base64.b64encode(r.content).decode('ascii')
                            })
                        elif not is_gif and ctype in ('image/png', 'image/jpeg', 'image/webp'):
                            images.append({
                                'mimeType': ctype,
                                'data': base64.b64encode(r.content).decode('ascii')
                            })
                except Exception as e:
                    logging.debug(f"[AI Support] Image download error ({fname}): {e}")
            elif is_txt and len(text_snippets) < 2:
                if size and size > AI_MAX_TEXT_BYTES:
                    continue
                try:
                    r = await dl_client.get(url)
                    if r.status_code == 200 and len(r.content) <= AI_MAX_TEXT_BYTES:
                        decoded = r.content.decode('utf-8', errors='replace').strip()
                        if decoded:
                            text_snippets.append(f"[Ek Dosya: {fname}]\n```\n{decoded[:4500]}\n```")
                except Exception as e:
                    logging.debug(f"[AI Support] Text attachment error ({fname}): {e}")

    return images, text_snippets


async def _keep_typing(channel_id: str, stop_event: asyncio.Event, http_client: httpx.AsyncClient):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    while not stop_event.is_set():
        try:
            await http_client.post(
                f"https://discord.com/api/v10/channels/{channel_id}/typing",
                headers=headers,
                timeout=6.0
            )
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=7.5)
        except asyncio.TimeoutError:
            continue


SAFE_UPLOAD_EXTENSIONS = (
    '.txt', '.html', '.htm', '.css', '.js', '.ts', '.json', '.ini', '.cfg',
    '.py', '.php', '.cs', '.cpp', '.h', '.java', '.md', '.csv', '.xml',
    '.yaml', '.yml', '.sql', '.svg', '.log'
)


def _extract_ai_output_files(text: str):
    """AI yanıtındaki [[FILE:ad.uzanti]]...[[/FILE]] bloklarını güvenli Discord dosya eklerine ayırır."""
    if not text or '[[FILE:' not in text:
        return text, []

    files = []

    def _repl(match):
        raw_name = os.path.basename((match.group(1) or '').strip())
        safe_name = re.sub(r'[^a-zA-Z0-9._-]', '_', raw_name)
        if not safe_name or '.' not in safe_name:
            safe_name = 'dosya.txt'
        ext = '.' + safe_name.rsplit('.', 1)[-1].lower()
        if ext not in SAFE_UPLOAD_EXTENSIONS:
            safe_name = safe_name.rsplit('.', 1)[0] + '.txt'
        body = (match.group(2) or '').strip('\r\n')
        body = re.sub(r'\[\[?/FILE\]?\]?\s*$', '', body).strip('\r\n')
        # Gemini dosya içeriğini ```...``` kod bloğu içine aldıysa dış çitleri temizle
        fence_m = re.match(r'^```[a-zA-Z0-9_-]*\r?\n(.*?)\r?\n```\s*$', body, flags=re.DOTALL)
        if fence_m:
            body = fence_m.group(1)
        body = re.sub(r'\[\[?/FILE\]?\]?\s*$', '', body).strip('\r\n')
        raw_bytes = body.encode('utf-8')
        if body and len(raw_bytes) <= 100 * 1024 and len(files) < 3:
            files.append((safe_name, raw_bytes))
        return ''

    cleaned = re.sub(r'\[\[FILE:([^\]]+)\]\](.*?)\[\[?/FILE\]\]?', _repl, text, flags=re.DOTALL).strip()
    # Eğer [[FILE:...]] açılıp kapanmadan yanıt bittiyse kalanını da dosya olarak yakala
    if '[[FILE:' in cleaned:
        cleaned = re.sub(r'\[\[FILE:([^\]]+)\]\](.*)$', _repl, cleaned, flags=re.DOTALL).strip()
    cleaned = re.sub(r'\[\[?/FILE\]?\]?', '', cleaned).strip()
    if not cleaned and files:
        cleaned = "İstediğin dosya hazır:"
    return cleaned, files


def _validate_generated_files(files: list) -> list:
    """Oluşturulan HTML/Python/JSON dosyalarında bariz sözdizimi veya yarım kalma hatası varsa listeler."""
    errors = []
    for fname, fbytes in files:
        low = fname.lower()
        try:
            text = fbytes.decode('utf-8', errors='replace')
        except Exception:
            continue
        if low.endswith(('.html', '.htm')):
            t_low = text.lower()
            if '</html>' not in t_low or '</body>' not in t_low:
                errors.append(f"{fname}: HTML kapanış etiketleri eksik (kod yarım kalmış).")
            open_sc = len(re.findall(r'<script\b', t_low))
            close_sc = len(re.findall(r'</script>', t_low))
            if open_sc != close_sc:
                errors.append(f"{fname}: <script> ve </script> etiket sayıları eşleşmiyor.")
        elif low.endswith('.py'):
            try:
                compile(text, fname, 'exec')
            except SyntaxError as se:
                errors.append(f"{fname}: Python SyntaxError satır {se.lineno}: {se.msg}")
        elif low.endswith('.json'):
            try:
                json.loads(text)
            except Exception as je:
                errors.append(f"{fname}: Geçersiz JSON: {je}")
    return errors


async def _send_chunked_message(
    channel_id: str,
    text: str,
    http_client: httpx.AsyncClient,
    reply_to_msg_id: str = None
):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    clean_text, attached_files = _extract_ai_output_files((text or '').strip())
    if not clean_text and not attached_files:
        return None

    chunks = []
    max_len = 1900
    remaining = clean_text or ''
    while len(remaining) > max_len:
        split_at = remaining.rfind('\n', 0, max_len)
        if split_at < max_len // 2:
            split_at = remaining.rfind(' ', 0, max_len)
        if split_at < max_len // 3:
            split_at = max_len
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining or not chunks:
        chunks.append(remaining)

    last_sent_id = None
    for idx, chunk in enumerate(chunks):
        payload = {}
        if chunk:
            payload['content'] = chunk
        if idx == 0 and reply_to_msg_id:
            payload['message_reference'] = {
                'message_id': reply_to_msg_id,
                'channel_id': channel_id,
                'fail_if_not_exists': False
            }
        try:
            if idx == len(chunks) - 1 and attached_files:
                multipart_files = {
                    f'files[{f_idx}]': (fname, fbytes, 'text/plain; charset=utf-8')
                    for f_idx, (fname, fbytes) in enumerate(attached_files)
                }
                resp = await http_client.post(
                    f"https://discord.com/api/v10/channels/{channel_id}/messages",
                    headers=headers,
                    data={'payload_json': json.dumps(payload, ensure_ascii=False)},
                    files=multipart_files,
                    timeout=20.0
                )
            else:
                resp = await http_client.post(
                    f"https://discord.com/api/v10/channels/{channel_id}/messages",
                    headers=headers,
                    json=payload,
                    timeout=15.0
                )
            if resp.status_code not in (200, 201):
                logging.warning(f"[AI Support] Send message failed ({resp.status_code}): {resp.text[:180]}")
            else:
                sent_id = resp.json().get('id')
                if sent_id and idx == 0:
                    last_sent_id = str(sent_id)
        except Exception as e:
            logging.error(f"[AI Support] Send message error: {e}")
    return last_sent_id


async def _delete_support_thread_and_starter(thread_id: str, http_client: httpx.AsyncClient):
    """Destek alt başlığını ve ona bağlı #egeva-bot ana mesajını birlikte siler."""
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    support_threads.pop(thread_id, None)
    try:
        del_th = await http_client.delete(
            f"https://discord.com/api/v10/channels/{thread_id}",
            headers=headers,
            timeout=10.0
        )
        if del_th.status_code not in (200, 204, 404):
            logging.warning(f"[AI Support] Alt başlık silinemedi ({del_th.status_code}): {del_th.text[:140]}")
    except Exception as e:
        logging.debug(f"[AI Support] Alt başlık silme hatası ({thread_id}): {e}")

    try:
        del_msg = await http_client.delete(
            f"https://discord.com/api/v10/channels/{EGEVA_BOT_CHANNEL_ID}/messages/{thread_id}",
            headers=headers,
            timeout=10.0
        )
        if del_msg.status_code in (200, 204):
            logging.info(f"[AI Support] Alt başlık ve ana mesaj temizlendi: {thread_id}")
    except Exception as e:
        logging.debug(f"[AI Support] Ana mesaj silme hatası ({thread_id}): {e}")


async def handle_support_thread_update(d: dict, http_client: httpx.AsyncClient):
    """Alt başlık kapandığında/arşivlendiğinde hem başlığı hem bağlı ana mesajı temizler."""
    if str(d.get('parent_id', '')) != EGEVA_BOT_CHANNEL_ID:
        return
    tid = str(d.get('id', ''))
    if not tid:
        return
    meta = d.get('thread_metadata') or {}
    if meta.get('archived') or meta.get('locked'):
        await _delete_support_thread_and_starter(tid, http_client)


async def _resolve_support_target(msg: dict, http_client: httpx.AsyncClient):
    """
    Dönüş: (target_channel_id, starter_msg_dict_or_None, owner_id, is_new_thread)
    Destek kanalı veya altındaki bir destek thread'i değilse (None, None, None, False) döner.
    """
    cid = str(msg.get('channel_id', ''))
    mid = str(msg.get('id', ''))
    uid = str(msg.get('author', {}).get('id', ''))
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}

    if cid == EGEVA_BOT_CHANNEL_ID:
        return cid, None, uid, True

    if cid in non_support_channels:
        return None, None, None, False

    thread_meta = support_threads.get(cid)
    if not thread_meta:
        try:
            ch_resp = await http_client.get(f"https://discord.com/api/v10/channels/{cid}", headers=headers, timeout=10.0)
            if ch_resp.status_code != 200:
                return None, None, None, False
            ch_data = ch_resp.json()
            ch_type = ch_data.get('type')
            parent_id = str(ch_data.get('parent_id', ''))
            if ch_type in (10, 11, 12) and parent_id == EGEVA_BOT_CHANNEL_ID:
                owner_id = str(ch_data.get('owner_id', ''))
                starter_msg = None
                try:
                    st_resp = await http_client.get(
                        f"https://discord.com/api/v10/channels/{EGEVA_BOT_CHANNEL_ID}/messages/{cid}",
                        headers=headers,
                        timeout=10.0
                    )
                    if st_resp.status_code == 200:
                        starter_msg = st_resp.json()
                        owner_id = str(starter_msg.get('author', {}).get('id', '') or owner_id)
                except Exception:
                    pass
                support_threads[cid] = {
                    'owner_id': owner_id,
                    'last_active': time.time()
                }
                return cid, starter_msg, owner_id, False
            else:
                non_support_channels.add(cid)
                return None, None, None, False
        except Exception as e:
            logging.debug(f"[AI Support] Channel inspect error ({cid}): {e}")
            return None, None, None, False

    thread_meta['last_active'] = time.time()
    starter_msg = None
    try:
        st_resp = await http_client.get(
            f"https://discord.com/api/v10/channels/{EGEVA_BOT_CHANNEL_ID}/messages/{cid}",
            headers=headers,
            timeout=10.0
        )
        if st_resp.status_code == 200:
            starter_msg = st_resp.json()
    except Exception:
        pass
    return cid, starter_msg, thread_meta.get('owner_id', ''), False


async def _build_gemini_contents(
    current_msg: dict,
    thread_id: str,
    starter_msg: dict,
    is_new_thread: bool,
    http_client: httpx.AsyncClient
):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    history_msgs = []

    if not is_new_thread:
        if starter_msg:
            history_msgs.append(starter_msg)
        try:
            r = await http_client.get(
                f"https://discord.com/api/v10/channels/{thread_id}/messages?limit=14",
                headers=headers,
                timeout=10.0
            )
            if r.status_code == 200:
                fetched = list(reversed(r.json()))
                cur_mid = current_msg.get('id')
                seen_ids = {m.get('id') for m in history_msgs if m.get('id')}
                for fm in fetched:
                    fid = fm.get('id')
                    if fid and fid != cur_mid and fid not in seen_ids:
                        history_msgs.append(fm)
                        seen_ids.add(fid)
        except Exception as e:
            logging.debug(f"[AI Support] History fetch error ({thread_id}): {e}")

    history_msgs.append(current_msg)

    # Son mesajın ve gerekirse ilk mesajın görsellerini/GIF'lerini hazırla (maks 3 medya)
    ref_msg = current_msg.get('referenced_message')
    latest_sources = [current_msg]
    if isinstance(ref_msg, dict):
        latest_sources.append(ref_msg)

    latest_images, latest_texts = await _extract_media_from_message_list(latest_sources, max_images=3)

    starter_images = []
    starter_texts = []
    if not is_new_thread and starter_msg and starter_msg.get('id') != current_msg.get('id') and len(latest_images) < 3:
        starter_images, starter_texts = await _extract_media_from_message_list(
            [starter_msg],
            max_images=max(1, 3 - len(latest_images))
        )

    # Geçmişteki en son kod/metin dosyasını (botun veya kullanıcının yüklediği) indir ki mevcut kodu geliştirip düzeltebilsin
    latest_hist_file_msg_id = None
    latest_hist_file_snippets = []
    if not is_new_thread:
        for hm_rev in reversed(history_msgs[:-1]):
            atts = hm_rev.get('attachments') or []
            code_atts = [
                a for a in atts
                if str(a.get('filename') or '').lower().endswith(SAFE_UPLOAD_EXTENSIONS)
                and int(a.get('size') or 0) <= 65 * 1024
            ]
            if code_atts:
                latest_hist_file_msg_id = hm_rev.get('id')
                try:
                    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as f_client:
                        for ca in code_atts[:2]:
                            cu = ca.get('url') or ca.get('proxy_url')
                            if not cu:
                                continue
                            fr = await f_client.get(cu)
                            if fr.status_code == 200 and len(fr.content) <= 65 * 1024:
                                fbody = fr.content.decode('utf-8', errors='replace').strip()
                                if fbody:
                                    fname = ca.get('filename', 'dosya.txt')
                                    latest_hist_file_snippets.append(
                                        f"[Mevcut Dosya ({fname})]\n```\n{fbody[:45000]}\n```"
                                    )
                except Exception as fe:
                    logging.debug(f"[AI Support] History code file fetch error: {fe}")
                break

    contents = []
    for idx, hm in enumerate(history_msgs):
        m_type = hm.get('type', 0)
        if m_type not in (0, 19):
            continue
        author = hm.get('author', {})
        is_bot_msg = bool(author.get('bot')) and str(author.get('id')) == APPLICATION_ID
        if author.get('bot') and not is_bot_msg:
            continue

        raw_txt = (hm.get('content') or '').strip()
        raw_txt = re.sub(rf'<@!?{APPLICATION_ID}>', '', raw_txt).strip()
        role = 'model' if is_bot_msg else 'user'
        parts = []

        if idx == len(history_msgs) - 1 and role == 'user':
            ref_note = ''
            if isinstance(ref_msg, dict):
                ref_auth = ref_msg.get('author', {}).get('global_name') or ref_msg.get('author', {}).get('username', 'Kullanıcı')
                ref_body = (ref_msg.get('content') or '').strip()
                if ref_body:
                    ref_note = f"[Alıntılanan mesaj ({ref_auth}): {ref_body[:300]}]\n"
            extra_txt = '\n'.join(latest_texts)
            combined = '\n'.join(p for p in [ref_note + raw_txt if raw_txt or ref_note else '', extra_txt] if p).strip()
            if not combined and latest_images:
                combined = "Bu ekran görüntüsünü inceleyip sorunu veya durumu tespit eder misin?"
            elif not combined:
                combined = "Merhaba, bir konuda desteğe ihtiyacım var."
            for img in latest_images:
                parts.append({'inlineData': img})
            if combined:
                parts.append({'text': combined})
        else:
            msg_texts = [raw_txt] if raw_txt else []
            if starter_msg and hm.get('id') == starter_msg.get('id'):
                for img in starter_images:
                    parts.append({'inlineData': img})
                msg_texts.extend(starter_texts)
            if latest_hist_file_msg_id and hm.get('id') == latest_hist_file_msg_id and latest_hist_file_snippets:
                msg_texts.extend(latest_hist_file_snippets)
            elif hm.get('attachments') and not (starter_msg and hm.get('id') == starter_msg.get('id')):
                att_names = [a.get('filename', 'ek') for a in hm.get('attachments', [])]
                msg_texts.append(f"[Ekli dosyalar: {', '.join(att_names)}]")
            combined_hist = '\n'.join(t for t in msg_texts if t).strip()
            if combined_hist:
                parts.append({'text': combined_hist})

        if not parts:
            continue

        # Gemini API ardışık aynı rol (user-user / model-model) yerine dönüşümlü rol bekler
        if contents and contents[-1]['role'] == role:
            contents[-1]['parts'].extend(parts)
        else:
            contents.append({'role': role, 'parts': parts})

    # Gemini ilk turun 'user' olmasını ister
    while contents and contents[0]['role'] != 'user':
        contents.pop(0)

    return contents


async def _call_gemini_support(contents: list, extra_system_context: str = '') -> str:
    if not GEMINI_API_KEY or not contents:
        return ''

    full_system = AI_SUPPORT_SYSTEM_PROMPT
    if extra_system_context:
        full_system = f"{AI_SUPPORT_SYSTEM_PROMPT}\n\n{extra_system_context}"

    payload = {
        'systemInstruction': {
            'parts': [{'text': full_system}]
        },
        'contents': contents,
        'generationConfig': {
            'temperature': 0.3,
            'maxOutputTokens': 8192
        }
    }

    async with httpx.AsyncClient(timeout=35.0) as ai_client:
        for model_name in GEMINI_MODELS:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
            for attempt in range(2):
                try:
                    resp = await ai_client.post(url, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        candidates = data.get('candidates') or []
                        if candidates:
                            parts = candidates[0].get('content', {}).get('parts') or []
                            text_out = ''.join(
                                p.get('text', '')
                                for p in parts
                                if p.get('text') and not p.get('thought')
                            ).strip()
                            if text_out:
                                logging.info(f"[AI Support] Yanıt üretildi ({model_name})")
                                return text_out
                        logging.warning(f"[AI Support] {model_name} boş yanıt döndürdü.")
                        break
                    elif resp.status_code in (429, 503):
                        logging.warning(f"[AI Support] {model_name} HTTP {resp.status_code}, yedek modele geçiliyor...")
                        break
                    else:
                        logging.error(f"[AI Support] {model_name} HTTP {resp.status_code}: {resp.text[:200]}")
                        break
                except Exception as e:
                    logging.warning(f"[AI Support] {model_name} deneme {attempt + 1} hatası: {e}")
                    await asyncio.sleep(0.5)

    return ''


def _is_only_emoji_or_gif(msg: dict) -> bool:
    """Mesaj yalnızca emoji(ler)den veya yalnızca GIF'ten (metinsiz) oluşuyorsa True döner."""
    content = (msg.get('content') or '').strip()
    attachments = msg.get('attachments') or []
    embeds = msg.get('embeds') or []

    # Ekli dosya varsa: GIF dışında gerçek görsel veya log/metin dosyası ise destek mesajıdır
    for att in attachments:
        fname = str(att.get('filename') or '').lower()
        ctype = str(att.get('content_type') or '').lower()
        is_gif_att = (ctype == 'image/gif') or fname.endswith('.gif')
        if not is_gif_att:
            return False

    # Özel Discord emojilerini ve bot etiketini temizle
    no_emoji_txt = re.sub(r'<a?:[a-zA-Z0-9_]+:\d+>', '', content)
    no_emoji_txt = re.sub(rf'<@!?{APPLICATION_ID}>', '', no_emoji_txt).strip()

    # URL'leri ayır
    urls = re.findall(r'https?://\S+', no_emoji_txt, re.IGNORECASE)
    text_without_urls = re.sub(r'https?://\S+', '', no_emoji_txt).strip()

    # Gerçek metin (harf veya rakam) varsa emoji-only / gif-only değildir
    has_real_text = bool(re.search(r'[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]', text_without_urls))
    if has_real_text:
        return False

    # Metin yokken GIF dışı bir URL veya GIF dışı embed görseli varsa işle
    for u in urls:
        ul = u.lower().split('?')[0]
        if not (ul.endswith('.gif') or 'tenor.com/' in ul or 'giphy.com/' in ul):
            return False

    for emb in embeds:
        etype = str(emb.get('type') or '').lower()
        eurl = str(emb.get('url') or '').lower().split('?')[0]
        t_ct = str((emb.get('thumbnail') or {}).get('content_type') or '').lower()
        is_gif_emb = (
            etype == 'gifv'
            or eurl.endswith('.gif')
            or t_ct == 'image/gif'
            or 'tenor.com/' in eurl
            or 'giphy.com/' in eurl
        )
        if not is_gif_emb and (emb.get('image') or emb.get('thumbnail')):
            return False

    return True


async def handle_ai_support_message(msg: dict, http_client: httpx.AsyncClient):
    """#🤖・egeva-bot kanalı ve alt başlıklarında YouTube Katıl üyelerine 7/24 AI destek verir."""
    if msg.get('webhook_id'):
        return
    author = msg.get('author') or {}
    if author.get('bot'):
        return

    # Sadece normal mesaj (0) ve yanıt (19) işlenir; thread oluşturma/pin gibi sistem mesajları atlanır
    if msg.get('type', 0) not in (0, 19):
        return

    mid = str(msg.get('id', ''))
    if not mid or mid in ai_processed_msg_set:
        return
    if len(ai_processed_msg_ids) == ai_processed_msg_ids.maxlen:
        oldest = ai_processed_msg_ids[0]
        ai_processed_msg_set.discard(oldest)
    ai_processed_msg_ids.append(mid)
    ai_processed_msg_set.add(mid)

    uid = str(author.get('id', ''))
    if not uid:
        return

    target_cid, starter_msg, thread_owner_id, is_new_thread = await _resolve_support_target(msg, http_client)
    if not target_cid:
        return

    content_raw = (msg.get('content') or '').strip()
    attachments = msg.get('attachments') or []
    if not content_raw and not attachments:
        return

    if _is_only_emoji_or_gif(msg):
        return

    member_roles = set(str(r) for r in (msg.get('member') or {}).get('roles', []))
    if not member_roles and uid != OWNER_USER_ID:
        member_roles = await _fetch_member_roles(uid, http_client)

    is_member = _is_youtube_or_staff_member(uid, member_roles)
    is_staff = _is_staff_or_owner(uid, member_roles)

    if not is_member:
        if is_new_thread:
            asyncio.create_task(_delete_msg_later(EGEVA_BOT_CHANNEL_ID, mid, 15, http_client))
            now = time.time()
            if now - non_member_notice_cooldown.get(uid, 0.0) >= 60.0:
                non_member_notice_cooldown[uid] = now
                warn_mid = await _send_chunked_message(
                    EGEVA_BOT_CHANNEL_ID,
                    "Bu akıllı destek asistanı yalnızca **YouTube Katıl** üyelerine ve **Sunucu Destekçilerine (Booster)** özeldir. "
                    "YouTube Katıl üyesiysen Discord hesabını YouTube ile bağlayarak veya sunucuya boost basarak kullanabilirsin.",
                    http_client,
                    reply_to_msg_id=mid
                )
                if warn_mid:
                    asyncio.create_task(_delete_msg_later(EGEVA_BOT_CHANNEL_ID, warn_mid, 15, http_client))
        return

    # Destek başlığı içinde başlık sahibi veya yetkili "çözüldü" yazarsa başlığı ve ana mesajı 5 sn içinde sil
    if not is_new_thread and _is_resolved_command(content_raw) and (not thread_owner_id or uid == thread_owner_id or is_staff):
        await _send_chunked_message(
            target_cid,
            "✅ Sorun çözüldü olarak işaretlendi. Bu destek başlığı **5 saniye** içinde siliniyor...",
            http_client,
            reply_to_msg_id=mid
        )
        await asyncio.sleep(5)
        await _delete_support_thread_and_starter(target_cid, http_client)
        return

    # Mevcut bir destek thread'inde yalnızca konuyu açan kişiye yanıt ver (yetkili dahil başkasına yanıt verme)
    if not is_new_thread and thread_owner_id and uid != thread_owner_id:
        return

    now = time.time()
    if now - ai_user_cooldowns.get(uid, 0.0) < AI_USER_COOLDOWN_SEC:
        return
    ai_user_cooldowns[uid] = now

    if not is_staff:
        bdq = ai_user_burst_tracker[uid]
        while bdq and (now - bdq[0]) > AI_BURST_WINDOW_SEC:
            bdq.popleft()
        if len(bdq) >= AI_BURST_LIMIT:
            if now - quota_notice_cooldown.get(uid, 0.0) >= 30.0:
                quota_notice_cooldown[uid] = now
                await _send_chunked_message(
                    target_cid,
                    "Çok hızlı arka arkaya soru soruyorsun, lütfen biraz bekle.",
                    http_client,
                    reply_to_msg_id=mid
                )
            return

        today_tr = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).strftime('%Y-%m-%d')
        quota_allowed = None
        if BOT_QUOTA_URL and BOT_PROXY_SECRET:
            try:
                q_resp = await http_client.post(
                    BOT_QUOTA_URL,
                    headers={'X-Bot-Proxy-Key': BOT_PROXY_SECRET},
                    json={'uid': uid, 'day': today_tr, 'limit': AI_DAILY_LIMIT, 'mode': 'consume'},
                    timeout=6.0,
                )
                if q_resp.status_code == 200:
                    q_data = q_resp.json()
                    quota_allowed = bool(q_data.get('allowed', True))
                    ai_daily_usage[uid] = [today_tr, int(q_data.get('count', 0))]
            except Exception as qe:
                logging.debug(f"[AI Support] Remote quota check error: {qe}")

        if quota_allowed is None:
            prev_day, prev_count = ai_daily_usage.get(uid, [today_tr, 0])
            if prev_day != today_tr:
                prev_count = 0
            if prev_count >= AI_DAILY_LIMIT:
                quota_allowed = False
            else:
                quota_allowed = True
                ai_daily_usage[uid] = [today_tr, prev_count + 1]
                _save_ai_usage()

        if not quota_allowed:
            if now - quota_notice_cooldown.get(uid, 0.0) >= 60.0:
                quota_notice_cooldown[uid] = now
                await _send_chunked_message(
                    target_cid,
                    f"Günlük **{AI_DAILY_LIMIT}** mesajlık destek kotan doldu, yarın tekrar gel!",
                    http_client,
                    reply_to_msg_id=mid
                )
            return

        bdq.append(now)

    if not GEMINI_API_KEY:
        logging.warning("[AI Support] GEMINI_API_KEY ortam değişkeni tanımlı değil!")
        await _send_chunked_message(
            target_cid,
            "Yapay zeka destek servisi şu an yapılandırılıyor, lütfen biraz sonra tekrar dene.",
            http_client,
            reply_to_msg_id=mid
        )
        return

    display_name = (msg.get('member') or {}).get('nick') or author.get('global_name') or author.get('username') or 'Üye'
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}

    reply_channel_id = target_cid
    reply_ref_id = None
    if is_new_thread:
        has_images = any(
            str(a.get('content_type') or '').startswith('image/') or str(a.get('filename') or '').lower().endswith(IMAGE_EXTENSIONS)
            for a in attachments
        )
        thread_title = _make_thread_title(display_name, content_raw, has_images)
        try:
            th_resp = await http_client.post(
                f"https://discord.com/api/v10/channels/{EGEVA_BOT_CHANNEL_ID}/messages/{mid}/threads",
                headers=headers,
                json={'name': thread_title, 'auto_archive_duration': 60},
                timeout=12.0
            )
            if th_resp.status_code in (200, 201):
                reply_channel_id = str(th_resp.json().get('id', EGEVA_BOT_CHANNEL_ID))
                support_threads[reply_channel_id] = {
                    'owner_id': uid,
                    'last_active': time.time()
                }
            else:
                logging.warning(f"[AI Support] Thread oluşturulamadı ({th_resp.status_code}): {th_resp.text[:160]}")
                reply_ref_id = mid
        except Exception as e:
            logging.warning(f"[AI Support] Thread oluşturma hatası: {e}")
            reply_ref_id = mid
    else:
        reply_ref_id = mid

    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(_keep_typing(reply_channel_id, stop_typing, http_client))
    try:
        contents = await _build_gemini_contents(
            msg,
            reply_channel_id,
            starter_msg,
            is_new_thread,
            http_client
        )
        dbd_context = await _build_egeva_dbd_context(contents, http_client)
        web_context = await _build_live_web_context(msg, dbd_context)
        combined_extra = '\n\n'.join(c for c in (web_context, dbd_context) if c)
        answer = await _call_gemini_support(contents, extra_system_context=combined_extra)
        if answer and '[[FILE:' in answer:
            _, gen_files = _extract_ai_output_files(answer)
            val_errors = _validate_generated_files(gen_files)
            if val_errors:
                logging.warning(f"[AI Support] Üretilen dosya doğrulama hatası, otomatik düzeltiliyor: {val_errors}")
                repair_contents = list(contents) + [
                    {'role': 'model', 'parts': [{'text': answer}]},
                    {'role': 'user', 'parts': [{'text': (
                        "Ürettiğin dosyada şu teknik/sözdizimi hataları tespit edildi:\n- "
                        + "\n- ".join(val_errors)
                        + "\nLütfen tüm kodu baştan sona kontrol edip çalışır, eksiksiz ve kapanış etiketleri tam olacak şekilde `[[FILE:...]]...[[/FILE]]` formatında yeniden üret."
                    )}]}
                ]
                repaired = await _call_gemini_support(repair_contents, extra_system_context=combined_extra)
                if repaired:
                    answer = repaired
    finally:
        stop_typing.set()
        typing_task.cancel()

    if not answer:
        answer = (
            "Şu an yapay zeka servisinden yanıt alınamadı. "
            "Birazdan tekrar dener misin? Sorun devam ederse ekran görüntüsü veya hata detayını tekrar paylaşabilirsin."
        )

    await _send_chunked_message(reply_channel_id, answer, http_client, reply_to_msg_id=reply_ref_id)


# =============================================================================
# --- YouTube Senkronizasyon Tetikleyicisi (Tüm Duyurular SADECE Onaylıdır) ---
# =============================================================================
async def youtube_sync_pinger(http_client: httpx.AsyncClient):
    """
    Render bulut botu Discord duyuru kanalına KESİNLİKLE doğrudan mesaj atmaz!
    Sadece egeva.tr üzerindeki güvenli onay mekanizmasını periyodik olarak tetikler.
    Tüm onay ve duyuru süreci egeva.tr (cPanel) üzerinden Ege'nin buton tıklamasıyla yönetilir.
    """
    logging.info("[YouTube] YouTube sync pinger started (delegated to egeva.tr)...")
    await asyncio.sleep(20)
    while True:
        try:
            r = await http_client.get("https://egeva.tr/api/youtube_checker.php", timeout=15.0)
            logging.debug(f"[YouTube] Checker ping status: {r.status_code}")
        except Exception as e:
            logging.debug(f"[YouTube] Checker ping error: {e}")
        await asyncio.sleep(120)


async def shrine_autopost_pinger(http_client: httpx.AsyncClient):
    """Her Salı 18:00 TSİ'de Sırlar Mabedi yenilendiğinde görsel kartı otomatik #sırlar-mabedi kanalına yollar."""
    logging.info("[Shrine] Weekly Shrine autopost watcher started...")
    await asyncio.sleep(35)
    while True:
        try:
            r = await http_client.post(
                "https://egeva.tr/api/shrine_autopost.php",
                headers={"X-Bot-Proxy-Key": LEVELS_BOT_KEY, "Content-Type": "application/json"},
                json={},
                timeout=25.0
            )
            if r.status_code == 200:
                res_j = r.json()
                if res_j.get('status') == 'posted':
                    logging.info(f"🔮 [Shrine] Yeni Sırlar Mabedi kanala atıldı! (week={res_j.get('weekKey')})")
        except Exception as e:
            logging.debug(f"[Shrine] Autopost ping error: {e}")
        await asyncio.sleep(180)

# =============================================================================
# --- Moderasyon ve Slash Komutları (/ban, /kick, IP Ban) ---
# =============================================================================

async def respond_interaction(http_client: httpx.AsyncClient, interaction_id: str, interaction_token: str, content: str = None, embeds: list = None, ephemeral: bool = False):
    """Slash komutuna anlık yanıt verir."""
    url = f"https://discord.com/api/v10/interactions/{interaction_id}/{interaction_token}/callback"
    data = {"type": 4, "data": {}}
    if content:
        data["data"]["content"] = content
    if embeds:
        data["data"]["embeds"] = embeds
    if ephemeral:
        data["data"]["flags"] = 64
    try:
        await http_client.post(url, json=data, timeout=10.0)
    except Exception as e:
        logging.error(f"[Interaction] Response error: {e}")

async def defer_interaction(http_client: httpx.AsyncClient, interaction_id: str, interaction_token: str):
    """Etkileşimi defer eder (Bot düşünüyor...)."""
    url = f"https://discord.com/api/v10/interactions/{interaction_id}/{interaction_token}/callback"
    try:
        await http_client.post(url, json={"type": 5}, timeout=10.0)
    except Exception as e:
        logging.error(f"[Interaction] Defer error: {e}")

async def edit_original_interaction(http_client: httpx.AsyncClient, interaction_token: str, content: str = None, embeds: list = None):
    """Deferred etkileşimi düzenleyerek sonucu gösterir."""
    url = f"https://discord.com/api/v10/webhooks/{APPLICATION_ID}/{interaction_token}/messages/@original"
    payload = {}
    if content is not None:
        payload["content"] = content
    if embeds is not None:
        payload["embeds"] = embeds
    try:
        await http_client.patch(url, json=payload, timeout=10.0)
    except Exception as e:
        logging.error(f"[Interaction] Edit original error: {e}")

async def fetch_user_info(user_id: str, http_client: httpx.AsyncClient):
    """Discord API'den kullanıcı profilini (sunucuda olmasa dahi) çeker."""
    try:
        headers = {'Authorization': f'Bot {BOT_TOKEN}'}
        r = await http_client.get(f"https://discord.com/api/v10/users/{user_id}", headers=headers, timeout=10.0)
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        logging.debug(f"[User Fetch] Error fetching user {user_id}: {e}")
    return {}

async def sync_slash_commands(http_client: httpx.AsyncClient):
    """Guild slash komutlarını güvenli izinlerle Discord API'ye kaydeder/günceller."""
    commands = [
        {
            "name": "sirlarmabedi",
            "description": "Sırlar Mabedi'ndeki güncel bilgileri gösterir.",
            "dm_permission": False
        },
        {
            "name": "dizilimler",
            "description": "Dead by Daylight katil ve kurban dizilimlerini gösterir.",
            "dm_permission": False
        },
        {
            "name": "sandik",
            "description": "Rastgele bir Dead by Daylight karakteri ve dizilimi seçer.",
            "dm_permission": False
        },
        {
            "name": "yardim",
            "description": "Egeva Discord komutları hakkında bilgi verir.",
            "dm_permission": False
        },
        {
            "name": "kick",
            "description": "Bir üyeyi sunucudan atar.",
            "default_member_permissions": "2",
            "dm_permission": False,
            "options": [
                {
                    "name": "kullanici",
                    "description": "Sunucudan atılacak kullanıcıyı seçin",
                    "type": 6,
                    "required": True
                },
                {
                    "name": "sebep",
                    "description": "Atılma sebebi",
                    "type": 3,
                    "required": False
                }
            ]
        },
        {
            "name": "ban",
            "description": "Kullanıcıyı sunucudan yasaklar.",
            "default_member_permissions": "4",
            "dm_permission": False,
            "options": [
                {
                    "name": "kullanici",
                    "description": "Yasaklanacak kullanıcı (Sunucudaysa buradan seçin)",
                    "type": 6,
                    "required": False
                },
                {
                    "name": "kullanici_id",
                    "description": "Kullanıcı ID'si (Sunucuda yoksa veya ID ile banlamak için)",
                    "type": 3,
                    "required": False
                },
                {
                    "name": "sebep",
                    "description": "Yasaklanma sebebi",
                    "type": 3,
                    "required": False
                },
                {
                    "name": "mesajlari_sil",
                    "description": "Kullanıcının son mesajlarını silme süresi",
                    "type": 4,
                    "required": False,
                    "choices": [
                        {"name": "Mesajları silme", "value": 0},
                        {"name": "Son 24 saatteki mesajları sil", "value": 86400},
                        {"name": "Son 7 gündeki mesajları sil", "value": 604800}
                    ]
                }
            ]
        },
        {
            "name": "timeout",
            "description": "Bir üyeyi geçici olarak susturur.",
            "default_member_permissions": "1099511627776",
            "dm_permission": False,
            "options": [
                {
                    "name": "kullanici",
                    "description": "Susturulacak kullanıcı",
                    "type": 6,
                    "required": True
                },
                {
                    "name": "dakika",
                    "description": "Susturma süresi",
                    "type": 4,
                    "required": True,
                    "choices": [
                        {"name": "5 dakika", "value": 5},
                        {"name": "10 dakika", "value": 10},
                        {"name": "30 dakika", "value": 30},
                        {"name": "1 saat", "value": 60},
                        {"name": "1 gün", "value": 1440},
                        {"name": "3 gün", "value": 4320},
                        {"name": "7 gün", "value": 10080}
                    ]
                },
                {
                    "name": "sebep",
                    "description": "Susturma sebebi",
                    "type": 3,
                    "required": False
                }
            ]
        },
        {
            "name": "bagla",
            "description": "Egeva site hesabÄ±nÄ± tek tÄ±kla Discord hesabÄ±na baÄŸlar ve rollerini eÅŸitler.",
            "dm_permission": False
        },
        {
            "name": "hesabim",
            "description": "BaÄŸlÄ± Egeva hesabÄ±nÄ±, DBD saatini, kupalarÄ±nÄ± ve haftalÄ±k oyun puanlarÄ±nÄ± gÃ¶sterir.",
            "dm_permission": False,
            "options": [
                {
                    "name": "kullanici",
                    "description": "Bilgisine bakÄ±lacak Ã¼ye (boÅŸ bÄ±rakÄ±rsan kendin)",
                    "type": 6,
                    "required": False
                }
            ]
        },
        {
            "name": "level",
            "description": "Senin veya seÃ§tiÄŸin Ã¼yenin sohbet & ses seviye kartÄ±nÄ± gÃ¶sterir.",
            "dm_permission": False,
            "options": [
                {
                    "name": "kullanici",
                    "description": "Seviyesine bakÄ±lacak Ã¼ye (boÅŸ bÄ±rakÄ±rsan kendin)",
                    "type": 6,
                    "required": False
                }
            ]
        },
        {
            "name": "siralama",
            "description": "Sunucudaki en aktif sohbet ve ses seviye liderlerini gÃ¶sterir.",
            "dm_permission": False,
            "options": [
                {
                    "name": "kategori",
                    "description": "SÄ±ralama tÃ¼rÃ¼",
                    "type": 3,
                    "required": False,
                    "choices": [
                        {"name": "ğŸ† Genel Seviye (Sohbet + Ses)", "value": "total"},
                        {"name": "ğŸ’¬ En Ã‡ok Sohbet Edenler", "value": "chat"},
                        {"name": "ğŸ”Š En Ã‡ok Seste TakÄ±lanlar", "value": "voice"}
                    ]
                }
            ]
        }
    ]
    url = f"https://discord.com/api/v10/applications/{APPLICATION_ID}/guilds/{GUILD_ID}/commands"
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        r = await http_client.put(url, headers=headers, json=commands, timeout=12.0)
        if r.status_code in (200, 201):
            logging.info("✅ Egeva ve moderasyon slash komutları Discord'a senkronize edildi!")
        else:
            logging.error(f"❌ Slash komut senkronizasyon hatası: {r.status_code} - {r.text}")
    except Exception as e:
        logging.error(f"[Slash Sync] Error: {e}")

async def handle_kick_command(d, opt_dict, resolved_users, mod_id, mod_name, http_client: httpx.AsyncClient):
    i_id = d.get('id')
    i_token = d.get('token')
    target_id = str(opt_dict.get('kullanici', '')).strip()
    reason = opt_dict.get('sebep', 'Belirtilmedi')

    if not target_id:
        await respond_interaction(http_client, i_id, i_token, content="❌ Lütfen atılacak bir kullanıcı seçin.", ephemeral=True)
        return

    if target_id == mod_id:
        await respond_interaction(http_client, i_id, i_token, content="❌ Kendinizi sunucudan atamazsınız!", ephemeral=True)
        return

    if target_id == APPLICATION_ID:
        await respond_interaction(http_client, i_id, i_token, content="❌ Beni sunucudan atamazsınız! 😄", ephemeral=True)
        return

    # Defer (Düşünüyor...)
    await defer_interaction(http_client, i_id, i_token)

    target_user = resolved_users.get(target_id, {})
    if not target_user:
        target_user = await fetch_user_info(target_id, http_client)
    target_name = target_user.get('global_name') or target_user.get('username') or f"Kullanıcı ({target_id})"
    target_avatar = get_avatar_url(target_user)

    headers = {
        'Authorization': f'Bot {BOT_TOKEN}',
        'X-Audit-Log-Reason': f"{mod_name}: {reason}"
    }
    url = f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{target_id}"

    try:
        resp = await http_client.delete(url, headers=headers, timeout=12.0)
        if resp.status_code == 204:
            embed = {
                'title': '👢 Bir Üye Sunucudan Atıldı (Kick)',
                'color': 0xFEE75C,
                'thumbnail': {'url': target_avatar},
                'fields': [
                    {'name': '👤 Atılan Kullanıcı:', 'value': f"<@{target_id}> (`{target_name}`)", 'inline': True},
                    {'name': '🆔 Kullanıcı ID:', 'value': f"`{target_id}`", 'inline': True},
                    {'name': '🛡️ Yetkili:', 'value': f"<@{mod_id}> (`{mod_name}`)", 'inline': False},
                    {'name': '📝 Atılma Sebebi:', 'value': f"{reason}", 'inline': False}
                ],
                'footer': {'text': 'Egeva Moderasyon Sistemi'},
                'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
            }
            await edit_original_interaction(http_client, i_token, embeds=[embed])
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers={'Authorization': f'Bot {BOT_TOKEN}'},
                json={'embeds': [embed]}
            )
        elif resp.status_code == 403:
            await edit_original_interaction(http_client, i_token, content=f"❌ **Yetki Hatası!** <@{target_id}> kullanıcısını sunucudan atamıyorum. (Kullanıcının rolü botun rolünden daha yüksek veya sunucu sahibi).")
        elif resp.status_code == 404:
            await edit_original_interaction(http_client, i_token, content=f"❌ **Bulunamadı!** <@{target_id}> kullanıcısı şu anda bu sunucuda bulunmuyor.")
        else:
            await edit_original_interaction(http_client, i_token, content=f"❌ Kullanıcı atılamadı! (Hata kodu: {resp.status_code})")
    except Exception as e:
        logging.error(f"[Kick] Error: {e}")
        await edit_original_interaction(http_client, i_token, content=f"❌ Bir hata oluştu: {e}")

async def handle_ban_command(d, opt_dict, resolved_users, mod_id, mod_name, http_client: httpx.AsyncClient):
    i_id = d.get('id')
    i_token = d.get('token')

    raw_target = opt_dict.get('kullanici') or opt_dict.get('kullanici_id')
    if not raw_target:
        await respond_interaction(http_client, i_id, i_token, content="❌ Lütfen yasaklanacak bir kullanıcı seçin veya geçerli bir Kullanıcı ID'si girin!", ephemeral=True)
        return

    # ID temizleme (<@1234...> -> 1234...)
    target_id = re.sub(r'[^0-9]', '', str(raw_target).strip())
    if not target_id or not (15 <= len(target_id) <= 22):
        await respond_interaction(http_client, i_id, i_token, content=f"❌ **Geçersiz ID!** `{raw_target}` geçerli bir Discord kullanıcı ID formatı değil.", ephemeral=True)
        return

    if target_id == mod_id:
        await respond_interaction(http_client, i_id, i_token, content="❌ Kendinizi sunucudan yasaklayamazsınız!", ephemeral=True)
        return

    if target_id == APPLICATION_ID:
        await respond_interaction(http_client, i_id, i_token, content="❌ Beni sunucudan yasaklayamazsınız! 😄", ephemeral=True)
        return

    reason = opt_dict.get('sebep', 'Belirtilmedi')
    delete_seconds = int(opt_dict.get('mesajlari_sil', 0))
    delete_desc = "Silinmedi"
    if delete_seconds == 86400:
        delete_desc = "Son 24 saatteki mesajlar silindi"
    elif delete_seconds == 604800:
        delete_desc = "Son 7 gündeki mesajlar silindi"

    # Defer (Düşünüyor...)
    await defer_interaction(http_client, i_id, i_token)

    target_user = resolved_users.get(target_id, {})
    if not target_user:
        target_user = await fetch_user_info(target_id, http_client)
    target_name = target_user.get('global_name') or target_user.get('username') or f"Kullanıcı ({target_id})"
    target_avatar = get_avatar_url(target_user)

    headers = {
        'Authorization': f'Bot {BOT_TOKEN}',
        'X-Audit-Log-Reason': f"{mod_name}: {reason}"
    }
    payload = {'delete_message_seconds': delete_seconds}
    url = f"https://discord.com/api/v10/guilds/{GUILD_ID}/bans/{target_id}"

    try:
        resp = await http_client.put(url, headers=headers, json=payload, timeout=12.0)
        if resp.status_code in (200, 201, 204):
            embed = {
                'title': '🔨 Bir Kullanıcı Sunucudan Yasaklandı',
                'color': 0xED4245,
                'thumbnail': {'url': target_avatar},
                'fields': [
                    {'name': '👤 Yasaklanan Kullanıcı:', 'value': f"<@{target_id}> (`{target_name}`)", 'inline': True},
                    {'name': '🆔 Kullanıcı ID:', 'value': f"`{target_id}`", 'inline': True},
                    {'name': '🛡️ Yetkili (Moderatör):', 'value': f"<@{mod_id}> (`{mod_name}`)", 'inline': False},
                    {'name': '📝 Yasaklanma Sebebi:', 'value': f"{reason}", 'inline': False},
                    {'name': '🗑️ Mesaj Temizleme:', 'value': f"{delete_desc}", 'inline': True}
                ],
                'footer': {'text': 'Egeva Moderasyon Sistemi'},
                'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
            }
            await edit_original_interaction(http_client, i_token, embeds=[embed])
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers={'Authorization': f'Bot {BOT_TOKEN}'},
                json={'embeds': [embed]}
            )
        elif resp.status_code == 403:
            await edit_original_interaction(http_client, i_token, content=f"❌ **Yetki Hatası!** <@{target_id}> kullanıcısını yasaklayamıyorum. (Kullanıcının rolü botun rolünden daha yüksek veya sunucu sahibi).")
        else:
            await edit_original_interaction(http_client, i_token, content=f"❌ Kullanıcı yasaklanamadı! (Hata kodu: {resp.status_code})")
    except Exception as e:
        logging.error(f"[Ban] Error: {e}")
        await edit_original_interaction(http_client, i_token, content=f"❌ Bir hata oluştu: {e}")

async def handle_timeout_command(d, opt_dict, resolved_users, mod_id, mod_name, http_client: httpx.AsyncClient):
    i_id = d.get('id')
    i_token = d.get('token')
    target_id = str(opt_dict.get('kullanici', '')).strip()
    minutes = int(opt_dict.get('dakika', 0))
    reason = opt_dict.get('sebep', 'Belirtilmedi')

    if not target_id:
        await respond_interaction(http_client, i_id, i_token, content="❌ Lütfen susturulacak kullanıcıyı seçin.", ephemeral=True)
        return
    if target_id == mod_id:
        await respond_interaction(http_client, i_id, i_token, content="❌ Kendinizi susturamazsınız.", ephemeral=True)
        return
    if target_id == APPLICATION_ID:
        await respond_interaction(http_client, i_id, i_token, content="❌ Botu susturamazsınız.", ephemeral=True)
        return
    if minutes < 1 or minutes > 40320:
        await respond_interaction(http_client, i_id, i_token, content="❌ Geçersiz susturma süresi.", ephemeral=True)
        return

    await defer_interaction(http_client, i_id, i_token)
    until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)
    headers = {
        'Authorization': f'Bot {BOT_TOKEN}',
        'Content-Type': 'application/json',
        'X-Audit-Log-Reason': f"{mod_name}: {reason}"
    }
    resp = await http_client.patch(
        f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{target_id}",
        headers=headers,
        json={'communication_disabled_until': until.isoformat()},
        timeout=12.0
    )

    if resp.status_code in (200, 204):
        target_user = resolved_users.get(target_id, {})
        if not target_user:
            target_user = await fetch_user_info(target_id, http_client)
        target_name = target_user.get('global_name') or target_user.get('username') or f"Kullanıcı ({target_id})"
        embed = {
            'title': '🔇 Üye Susturuldu',
            'color': 0xF1C40F,
            'fields': [
                {'name': '👤 Kullanıcı', 'value': f"<@{target_id}> (`{target_name}`)", 'inline': True},
                {'name': '🕒 Süre', 'value': f"{minutes} dakika", 'inline': True},
                {'name': '🛡️ Yetkili', 'value': f"<@{mod_id}> (`{mod_name}`)", 'inline': False},
                {'name': '📝 Sebep', 'value': reason, 'inline': False}
            ],
            'footer': {'text': 'Egeva Moderasyon Sistemi'},
            'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
        }
        await edit_original_interaction(http_client, i_token, embeds=[embed])
        await http_client.post(
            f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
            headers={'Authorization': f'Bot {BOT_TOKEN}'},
            json={'embeds': [embed]}
        )
    elif resp.status_code == 403:
        await edit_original_interaction(http_client, i_token, content="❌ Bu kullanıcıyı susturamıyorum; botun rolü kullanıcıdan düşük olabilir.")
    else:
        await edit_original_interaction(http_client, i_token, content=f"❌ Susturma uygulanamadı! (Hata kodu: {resp.status_code})")

async def handle_modva_role_command(d, mod_id, mod_name, http_client: httpx.AsyncClient):
    i_id = d.get('id')
    i_token = d.get('token')
    await defer_interaction(http_client, i_id, i_token)
    role_id, result = await ensure_modva_role(http_client)
    if role_id:
        await edit_original_interaction(
            http_client,
            i_token,
            content=f"✅ **ModVa** rolü hazır: <@&{role_id}>\nYetkiler: `Üye Atma` + `Üyeyi Susturma`.\nYönetici, rol yönetimi veya ban yetkisi verilmemiştir."
        )
    else:
        await edit_original_interaction(http_client, i_token, content=f"❌ ModVa rolü hazırlanamadı: {result}")

async def handle_interaction(d, http_client: httpx.AsyncClient):
    """Gelen Slash komutları (Interaction) olaylarını işler."""
    itype = d.get('type')
    if itype != 2:
        return

    i_id = d.get('id')
    i_token = d.get('token')
    cmd_data = d.get('data', {})
    cmd_name = cmd_data.get('name')
    member = d.get('member', {})
    user = member.get('user', {})
    mod_id = user.get('id', '0')
    mod_name = user.get('global_name') or user.get('username') or 'Yönetici'
    perms = int(member.get('permissions', 0))

    # Least-privilege komut yetkileri
    is_admin = (perms & 0x8) != 0 or mod_id == '982357125672095774'
    can_kick = is_admin or (perms & 0x2) != 0
    can_ban = is_admin or (perms & 0x4) != 0
    can_timeout = is_admin or (perms & (1 << 40)) != 0

    if cmd_name in ('kick',) and not can_kick:
        await respond_interaction(
            http_client, i_id, i_token,
            content="⛔ **Yetkiniz Yetersiz!**\nBu komut için `Üye Atma` yetkisi gerekir.",
            ephemeral=True
        )
        return
    if cmd_name in ('ban',) and not can_ban:
        await respond_interaction(
            http_client, i_id, i_token,
            content="⛔ **Yetkiniz Yetersiz!**\nBu komut için `Üyeleri Yasaklama` yetkisi gerekir.",
            ephemeral=True
        )
        return
    if cmd_name in ('timeout',) and not can_timeout:
        await respond_interaction(
            http_client, i_id, i_token,
            content="⛔ **Yetkiniz Yetersiz!**\nBu komut için `Üyeleri Susturma` yetkisi gerekir.",
            ephemeral=True
        )
        return
    if cmd_name == 'modva-role-kur' and not is_admin:
        await respond_interaction(
            http_client, i_id, i_token,
            content="⛔ **Yetkiniz Yetersiz!**\nRol kurma işlemi yalnızca sunucu sahibi veya Yönetici yetkisine sahiptir.",
            ephemeral=True
        )
        return

    options = cmd_data.get('options', [])
    opt_dict = {opt['name']: opt['value'] for opt in options}
    resolved_users = cmd_data.get('resolved', {}).get('users', {})

    if cmd_name == 'kick':
        await handle_kick_command(d, opt_dict, resolved_users, mod_id, mod_name, http_client)
    elif cmd_name == 'ban':
        await handle_ban_command(d, opt_dict, resolved_users, mod_id, mod_name, http_client)
    elif cmd_name == 'timeout':
        await handle_timeout_command(d, opt_dict, resolved_users, mod_id, mod_name, http_client)
    elif cmd_name == 'modva-role-kur':
        await handle_modva_role_command(d, mod_id, mod_name, http_client)

# --- Render Uyanık Tutucu Web Sunucusu ---

BOT_PROXY_URL = os.environ.get('BOT_PROXY_URL', 'https://egeva.tr/api/bot_proxy.php')
BOT_PROXY_SECRET = os.environ.get('BOT_PROXY_SECRET', 'egv_b0t_pr0xy_9f3a8c72e1d4')

GATEWAY_STATE = {
    "connected": False,
    "last_ready_ts": 0.0,
    "last_event_ts": 0.0,
    "last_ack_ts": 0.0,
    "intents": 0,
    "reconnects": 0,
    "proxy_fallbacks": 0,
    "last_error": "",
}


class ResilientDiscordClient(httpx.AsyncClient):
    """Render paylasimli IP'den Discord 429 yediginde otomatik retry + egeva.tr temiz IP proxy fallback uygular."""

    async def request(self, method, url, *args, **kwargs):
        # Discord X-Audit-Log-Reason başlığı ASCII olmalı (UTF-8 URL-encoded)
        hdrs = kwargs.get("headers")
        if isinstance(hdrs, dict):
            fixed_hdrs = None
            for hk, hv in hdrs.items():
                if str(hk).lower() == "x-audit-log-reason" and isinstance(hv, str) and not hv.isascii():
                    if fixed_hdrs is None:
                        fixed_hdrs = dict(hdrs)
                    fixed_hdrs[hk] = urllib.parse.quote(hv, safe=' ')
            if fixed_hdrs is not None:
                kwargs["headers"] = fixed_hdrs
        resp = await super().request(method, url, *args, **kwargs)
        url_str = str(url)
        if not url_str.startswith("https://discord.com/api/v10/"):
            return resp

        if resp.status_code in (429, 403):
            has_files = bool(kwargs.get("files") or kwargs.get("data"))
            if not has_files and BOT_PROXY_URL:
                path = url_str[len("https://discord.com"):]
                headers_in = kwargs.get("headers") or {}
                audit_reason = None
                for hk, hv in headers_in.items():
                    if str(hk).lower() == "x-audit-log-reason":
                        audit_reason = str(hv)
                proxy_payload = {
                    "method": str(method).upper(),
                    "path": path,
                    "json": kwargs.get("json"),
                    "audit_reason": audit_reason,
                }
                try:
                    GATEWAY_STATE["proxy_fallbacks"] += 1
                    p_resp = await super().post(
                        BOT_PROXY_URL,
                        headers={"X-Bot-Proxy-Key": BOT_PROXY_SECRET},
                        json=proxy_payload,
                        timeout=20.0,
                    )
                    if p_resp.status_code not in (429, 502, 503):
                        return p_resp
                except Exception as px_err:
                    logging.warning(f"Bot proxy fallback error: {px_err}")

            if resp.status_code == 429:
                retry_after = 2.0
                try:
                    retry_after = min(float(resp.headers.get("Retry-After") or resp.json().get("retry_after", 2.0)), 5.0)
                except Exception:
                    pass
                await asyncio.sleep(max(0.5, retry_after))
                resp = await super().request(method, url, *args, **kwargs)
        return resp


async def handle_health_check(request):
    now = time.time()
    ev_age = round(now - GATEWAY_STATE["last_event_ts"], 1) if GATEWAY_STATE["last_event_ts"] else -1
    ack_age = round(now - GATEWAY_STATE["last_ack_ts"], 1) if GATEWAY_STATE["last_ack_ts"] else -1
    return web.Response(
        text=json.dumps({
            "status": "OK",
            "gateway_connected": GATEWAY_STATE["connected"],
            "intents": GATEWAY_STATE["intents"],
            "last_event_age_sec": ev_age,
            "last_ack_age_sec": ack_age,
            "reconnects": GATEWAY_STATE["reconnects"],
            "proxy_fallbacks": GATEWAY_STATE["proxy_fallbacks"],
            "ai_support_enabled": bool(GEMINI_API_KEY),
            "web_search_provider": "serper" if SERPER_API_KEY else ("tavily" if TAVILY_API_KEY else "fallback"),
            "voice_tts": VOICE_LAST_DEBUG,
            "last_error": GATEWAY_STATE["last_error"],
        }, ensure_ascii=False),
        content_type="application/json"
    )

async def keep_awake_pinger():
    """Render free tier'ın uykuya dalmasını engellemek için her 9 dakikada bir HTTP isteği atar."""
    await asyncio.sleep(60) # Başlangıçta 1 dk bekle
    while True:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get("https://egeva-bot.onrender.com/health")
                logging.info(f"⏰ Keep-Alive Ping gönderildi: {r.status_code} (Render aktif tutuluyor)")
        except Exception as e:
            logging.debug(f"Keep-alive ping error: {e}")
        await asyncio.sleep(540) # Her 9 dakikada bir (15 dk dolmadan)

async def start_web_server():
    app = web.Application()
    app.router.add_get('/', handle_health_check)
    app.router.add_get('/health', handle_health_check)
    app.router.add_route('OPTIONS', '/api/bot-dms', handle_bot_dms_api)
    app.router.add_get('/api/bot-dms', handle_bot_dms_api)
    app.router.add_post('/api/bot-dms', handle_bot_dms_api)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', PORT)
    await site.start()
    logging.info(f"🌐 Health Check & Admin Bot DM API Server running on port {PORT} for Render!")
    asyncio.create_task(keep_awake_pinger())

# =============================================================================
# --- Sohbet & Sesli Kanal Seviye / XP Sistemi (Orantılı & Anti-Spam) ---
# =============================================================================
LEVELS_API_URL = 'https://egeva.tr/api/levels.php'
LEVELS_BOT_KEY = 'egv_b0t_pr0xy_9f3a8c72e1d4'
XP_EXCLUDED_CHAT_CHANNELS = {
    LOG_CHANNEL_ID,
    GELEN_GIDEN_CHANNEL_ID,
    '1575908103713595492',  # 🤖・owo
    '1583109696049651833',  # ⌨️・bot-komutları
    '1573442212270711085',  # 📹・video-onay
    '1574087310935462008',  # bot-ai-deneme
    '1581709394880495739',  # 🤖・egeva-bot (AI destek flood olmasın)
    '1403757222789386381',  # ✨・ses-kanalı-oluştur
}
AFK_VOICE_CHANNEL_ID = '1403352465029730365'
CHAT_XP_COOLDOWN_SEC = 60.0

last_chat_xp_ts = {}
pending_xp_events = {}       # uid -> {'discordId', 'displayName', 'avatarUrl', 'chatXp', 'messages', 'voiceXp', 'voiceMinutes', 'channelId'}
voice_member_meta = {}       # uid -> {'channel_id', 'self_mute', 'self_deaf', 'mute', 'deaf', 'is_bot', 'name', 'avatar'}
_EMOJI_STRIP_RE = re.compile(r'<a?:[a-zA-Z0-9_]+:\d+>|https?://\S+', re.IGNORECASE)


def _discord_avatar_from_user(u: dict) -> str:
    if not isinstance(u, dict):
        return ''
    uid = str(u.get('id', '') or '')
    av = str(u.get('avatar', '') or '')
    if uid and av:
        ext = 'gif' if av.startswith('a_') else 'png'
        return f"https://cdn.discordapp.com/avatars/{uid}/{av}.{ext}?size=256"
    return ''


def _queue_xp_event(uid: str, name: str, avatar: str, chat_xp: int = 0, msgs: int = 0, voice_xp: int = 0, voice_mins: int = 0, channel_id: str = ''):
    ev = pending_xp_events.get(uid)
    if not ev:
        ev = {
            'discordId': uid,
            'displayName': name or 'Üye',
            'avatarUrl': avatar or '',
            'chatXp': 0,
            'messages': 0,
            'voiceXp': 0,
            'voiceMinutes': 0,
            'channelId': ''
        }
        pending_xp_events[uid] = ev
    if name:
        ev['displayName'] = name
    if avatar:
        ev['avatarUrl'] = avatar
    ev['chatXp'] += max(0, int(chat_xp))
    ev['messages'] += max(0, int(msgs))
    ev['voiceXp'] += max(0, int(voice_xp))
    ev['voiceMinutes'] += max(0, int(voice_mins))
    if channel_id and chat_xp > 0:
        ev['channelId'] = channel_id


def track_chat_xp(d: dict):
    try:
        if not isinstance(d, dict):
            return
        if str(d.get('guild_id', '')) != GUILD_ID:
            return
        if d.get('type', 0) not in (0, 19):
            return
        author = d.get('author') or {}
        if author.get('bot') or author.get('system'):
            return
        uid = str(author.get('id', '') or '')
        if not uid:
            return
        cid = str(d.get('channel_id', '') or '')
        if cid in XP_EXCLUDED_CHAT_CHANNELS:
            return

        now = time.time()
        if (now - last_chat_xp_ts.get(uid, 0.0)) < CHAT_XP_COOLDOWN_SEC:
            return

        raw_content = (d.get('content') or '').strip()
        if raw_content.startswith(('!', '/', '.', '?', '-')) and len(raw_content) < 25:
            return

        clean_txt = _EMOJI_STRIP_RE.sub('', raw_content).strip()
        alnum_count = sum(1 for ch in clean_txt if ch.isalnum())
        has_att = bool(d.get('attachments'))
        if alnum_count < 3 and not has_att:
            return

        if len(clean_txt) >= 120 or (has_att and alnum_count >= 15):
            xp = 20
        elif len(clean_txt) >= 30:
            xp = 15
        else:
            xp = 10

        last_chat_xp_ts[uid] = now
        member = d.get('member') or {}
        d_name = member.get('nick') or author.get('global_name') or author.get('username') or 'Üye'
        avatar = _discord_avatar_from_user(author)
        _queue_xp_event(uid, d_name, avatar, chat_xp=xp, msgs=1, channel_id=cid)
    except Exception as e:
        logging.debug(f"[XP Chat] Track error: {e}")


def update_voice_member_xp_state(d: dict, member_hint: dict = None):
    try:
        uid = str(d.get('user_id', '') or '')
        if not uid:
            return
        cid = d.get('channel_id')
        if not cid:
            voice_member_meta.pop(uid, None)
            return

        m = d.get('member') or member_hint or {}
        u = m.get('user') or {}
        is_bot = bool(u.get('bot'))
        d_name = m.get('nick') or u.get('global_name') or u.get('username') or voice_member_meta.get(uid, {}).get('name', 'Üye')
        av = _discord_avatar_from_user(u) or voice_member_meta.get(uid, {}).get('avatar', '')

        voice_member_meta[uid] = {
            'channel_id': str(cid),
            'self_mute': bool(d.get('self_mute')),
            'self_deaf': bool(d.get('self_deaf')),
            'mute': bool(d.get('mute')),
            'deaf': bool(d.get('deaf')),
            'is_bot': is_bot,
            'name': d_name,
            'avatar': av
        }
    except Exception as e:
        logging.debug(f"[XP Voice] State error: {e}")


async def xp_flush_loop(http_client: httpx.AsyncClient):
    """Her 60 saniyede aktif ses üyelerini değerlendirip Sohbet + Ses XP'lerini kalıcı DB'ye işler."""
    logging.info("📈 [XP System] Chat + Voice XP loop started...")
    await asyncio.sleep(20)
    while True:
        try:
            # 1. Aktif ses kanallarındaki gerçek kullanıcıları grupla
            chan_members = defaultdict(list)
            for uid, meta in list(voice_member_meta.items()):
                cid = meta.get('channel_id')
                if not cid or cid == AFK_VOICE_CHANNEL_ID or cid in trigger_channel_ids:
                    continue
                if meta.get('is_bot'):
                    continue
                chan_members[cid].append((uid, meta))

            for cid, members in chan_members.items():
                # Tek başına 24/7 ses kasmayı engellemek için odada en az 2 gerçek üye olmalı
                if len(members) < 2:
                    continue
                for uid, meta in members:
                    if meta.get('self_deaf') or meta.get('deaf'):
                        continue  # Kulaklık tamamen kapalıysa XP yok
                    xp = 7 if (meta.get('self_mute') or meta.get('mute')) else 14
                    _queue_xp_event(
                        uid,
                        meta.get('name', 'Üye'),
                        meta.get('avatar', ''),
                        voice_xp=xp,
                        voice_mins=1
                    )

            # 2. Biriken olayları egeva.tr/api/levels.php'ye toplu gönder
            if pending_xp_events:
                batch = list(pending_xp_events.values())
                pending_xp_events.clear()
                r = await http_client.post(
                    LEVELS_API_URL,
                    headers={'X-Bot-Proxy-Key': LEVELS_BOT_KEY, 'Content-Type': 'application/json'},
                    json={'action': 'award_batch', 'events': batch},
                    timeout=15.0
                )
                if r.status_code == 200:
                    res_data = r.json()
                    for lu in res_data.get('levelUps', []):
                        try:
                            target_cid = lu.get('channelId') or ''
                            new_lvl = lu.get('newLevel', 1)
                            unlocked_role = lu.get('unlockedRoleId')
                            uid_str = lu.get('discordId')
                            # Sohbette level atladığında veya seste yeni rütbe açıldığında zarif kutlama gönder
                            if target_cid and target_cid not in XP_EXCLUDED_CHAT_CHANNELS:
                                msg_txt = f"📈 <@{uid_str}> **Seviye {new_lvl}** oldu!"
                                if unlocked_role:
                                    msg_txt += f" Yeni Rütbe: <@&{unlocked_role}>"
                                await http_client.post(
                                    f"https://discord.com/api/v10/channels/{target_cid}/messages",
                                    headers={'Authorization': f'Bot {BOT_TOKEN}'},
                                    json={'content': msg_txt, 'allowed_mentions': {'users': [uid_str]}},
                                    timeout=8.0
                                )
                            elif unlocked_role:
                                # Seste önemli rütbe açıldıysa #sohbet'te haber ver
                                msg_txt = f"🔊✨ <@{uid_str}> sesli kanallardaki aktifliğiyle **Seviye {new_lvl}** oldu ve <@&{unlocked_role}> rütbesine yükseldi!"
                                await http_client.post(
                                    f"https://discord.com/api/v10/channels/1402736225017790515/messages",
                                    headers={'Authorization': f'Bot {BOT_TOKEN}'},
                                    json={'content': msg_txt, 'allowed_mentions': {'users': [uid_str]}},
                                    timeout=8.0
                                )
                        except Exception as lu_err:
                            logging.debug(f"[XP Announce] Error: {lu_err}")
                else:
                    logging.warning(f"[XP System] Flush HTTP {r.status_code}: {r.text[:120]}")
        except Exception as e:
            logging.error(f"[XP System] Loop error: {e}")

        await asyncio.sleep(60)


# =============================================================================
# --- #p100-kanalı Yapay Zeka (Gemini Vision) Otomatik P100 Doğrulama Sistemi ---
# =============================================================================
P100_CHANNEL_ID = '1402736862128242860'
P100_ROLE_ID = '1402742636070305802'
P100_MAX_VIDEO_BYTES = 18 * 1024 * 1024
P100_BUFFER_TTL = 900  # 15 dk içinde parça parça atılan SS'leri birleştirir

p100_user_buffers = {}       # user_id -> {'msgs': [dict, ...], 'ts': float, 'keep_on_partial': bool}
p100_debounce_tasks = {}     # user_id -> asyncio.Task

P100_VISION_SYSTEM_PROMPT = """Sen Egeva Dead by Daylight Discord sunucusunun (#p100-kanalı) uzman P100 Başvuru ve Anti-Hile denetçisisin.
Görevin, oyuncunun gönderdiği ekran görüntülerini veya videoyu inceleyip **Prestij 100** rolünü hak edip etmediğini kesin olarak JSON formatında belirlemektir.

SUNUCU KURALLARI VE ONAY ŞARTLARI (GERÇEK ÖRNEKLERDEN EĞİTİLDİ):
1. ZORUNLU İKİ KANIT (Aynı mesajda, ardışık mesajlarda veya tek videoda gezerken):
   a) **Kan Ağı (Bloodweb) Ekranı (`has_bloodweb`):**
      - Üst menüden 3. sekme olan Kan Ağı (ağ sembolü) açık olmalı.
      - Sol üstte kırmızı/pembe altıgen **100** rozeti + `KAN AĞI SEVİYESİ 50` (veya `BLOODWEB LEVEL 50`) görünmeli, VEYA ortada dev pembe `100` Prestij geçiş ekranı görünmeli.
      - DİKKAT: Sağda karakter duruyor diye `KARAKTERLER / ÖZELLEŞTİRMELER` (kostüm) ekranı ASLA Kan Ağı sayılmaz!
   b) **Dizilim / Envanter Ekranı (`has_inventory_counts`):**
      - Üst menüden 2. sekme olan `DİZİLİM` (`LOADOUT`) açık olmalı.
      - Alttaki `ENVANTER` kısmında **EKLENTİLER** (`ADD-ONS`), **EŞYALAR** (`ITEMS`) veya **ADAKLAR** (`OFFERINGS`) sekmesi seçili olup ikonların altında **sayısal adetler** okunabiliyorsa GEÇERLİDİR.
      - **ÖNEMLİ KOLAYLIK (Üst Dizilim Slotları Yeterli!):** Kullanıcı altta yanlışlıkla `AVANTAJLAR` (`PERKS`) sekmesini açık bırakmış olsa bile, üstteki **`EŞYA / GÜÇ`, `EKLENTİLER` ve `ADAK`** kutularında **en az 3-4 adet sayısal değer** net okunuyorsa (örneğin `136`, `65`, `399`, `609` gibi) **BU DA TAMAMEN GEÇERLİDİR** (`has_inventory_counts: true`, `opened_wrong_inventory_tab: "NONE"`). Tekrar envanter SS'i isteme!
      - DİKKAT (`WRONG_TAB`): Sadece **hem** alt envanterde sayı yoksa **hem de** üstteki Eşya/Eklenti/Adak slotları boşsa/sayılar okunmuyorsa `MISSING_INVENTORY` (`PERKS`) veya `COSMETICS` döndür!

2. HESAP VE KARAKTER TUTARLILIĞI (`account_and_char_consistent`):
   - Kan Ağı ve Dizilim görsellerinde sol üstteki **karakter adı** aynı olmalı (örn. ikisi de `RENATO LYRA` veya ikisi de `GÛL` veya `FENG MİN`).
   - Sağ üst köşedeki **oyun içi kullanıcı adı** aynı olmalı (ve Auric Cells genelde sabit olur). Iridescent Shards (mor parça) ve Kan Puanı oyuncu iki SS arasında maç atıp seviye atladığı veya BP harcadığı için bir miktar artıp azalabilir (`8 333` -> `8 708` gibi farklar tamamen normaldir, ret sebebi değildir); farklı nick/hesap kesin ret sebebidir.

3. HİLE / UNLOCK-ALL / SAVE INJECTOR / MONTAJ TESPİTİ (`cheat_analysis`):
   - **TEMİZ (CLEAN):** Gerçek kasılmış bir P100 hesabında Envanterdeki **veya** üstteki `EŞYA / EKLENTİLER / ADAK` slotlarındaki adetler birbirinden farklı ve doğaldır (örnek geçerli gerçek P100 sayıları: `136, 65, 399, 609` veya `96, 108, 149, 176, 182, 205, 243, 678, 787` veya `44, 117, 121, 224, 450, 668, 769, 1034`). Kahverengi/sarı eklentiler genelde mor/pembeden daha yüksek sayıda olur.
   - **HİLE ŞÜPHELİ (`CHEAT_SUSPECT`) İŞARETLERİ:**
     1) Envanterdeki eşya/eklenti/adak adetlerinin **tümü veya büyük çoğunluğu aynı/tekdüze sabit sayıdaysa** (örn. hepsi `999`, hepsi `99`, hepsi `50`, hepsi `100`, hepsi `10`, hepsi `5` veya satır satır birebir aynı sayılar) -> KESİN `CHEAT_SUSPECT`!
     2) Karakter **100 Prestij** görünmesine rağmen envanterde neredeyse **hiç eşya/eklenti yoksa veya hepsi `0-5` arası boş/çok düşükse** (Bloodweb kasmadan hile/save basılmış) -> `CHEAT_SUSPECT`!
     3) Mantıksız/imkansız sayılar (`99999+`) veya `100` rozeti üstünde Photoshop/Paint font yaması, kutu izi varsa -> `CHEAT_SUSPECT`!

4. KARAR (`verdict` alanı SADECE aşağıdakilerden biri olmalı):
   - `"APPROVED"`: Kan Ağı (`100`) mevcutsa, **Envanterde VEYA üstteki Eşya/Eklenti/Adak slotlarında** organik/birbirinden farklı sayılar net okunuyorsa, hesap ve karakter tutarlıysa (altta `AVANTAJLAR` açık olsa bile üstteki 3-4 slot sayısı farklıysa ONAYLA!).
   - `"CHEAT_SUSPECT"`: Eşya adetleri eşit/tekdüze, P100 olup envanter/slot adetleri boş/çok düşük veya montaj şüphesi varsa.
   - `"MISSING_INVENTORY"`: Geçerli P100 Kan Ağı var ama **hem** Envanter/Eklentiler **hem de** üstteki Eşya/Eklenti/Adak sayıları yoksa.
   - `"MISSING_BLOODWEB"`: Geçerli P100 Dizilim/Envanter ekranı (sayılı eklenti/eşya) var ama `KAN AĞI` ekranı yoksa.
   - `"INCONSISTENT"`: İki görsel farklı karakterlere veya farklı Steam/DBD hesaplarına aitse.
   - `"MISSING_BOTH"`: Alakasız görsel, kostüm ekranı, bulanık/okunamayan ekran, internetten alınmış kırpılmış/beyaz arka planlı veya WATERMARK içeren tekil `100` ikonu, veya tam oyun içi arayüz yoksa (ikisi de geçersiz).

SADECE aşağıdaki şemada geçerli JSON döndür:
{
  "verdict": "APPROVED | CHEAT_SUSPECT | MISSING_INVENTORY | MISSING_BLOODWEB | INCONSISTENT | MISSING_BOTH",
  "has_bloodweb": true/false,
  "has_inventory_counts": true/false,
  "opened_wrong_inventory_tab": "NONE | PERKS | COSMETICS | OTHER",
  "is_prestige_100": true/false,
  "account_and_char_consistent": true/false,
  "character_name": "Örn: Renato Lyra",
  "in_game_name": "Örn: Kitten Enjoyer",
  "item_counts_observed": ["108", "97", "243", "678"],
  "cheat_risk_detail": "Varsa hile şüphesi detayı yoksa boş",
  "user_message_tr": "Kullanıcıya söylenecek kısa, samimi ve net Türkçe mesaj (en fazla 1-2 cümle)."
}"""


def _is_pure_gif_or_link_only_p100(msg: dict) -> bool:
    atts = msg.get('attachments') or []
    if atts:
        # Gerçek PNG/JPG/WEBP/Video dosyası varsa GIF değil
        for a in atts:
            fn = str(a.get('filename') or '').lower()
            ct = str(a.get('content_type') or '').lower()
            if (ct.startswith('image/') and ct != 'image/gif') or ct.startswith('video/') or fn.endswith(('.png', '.jpg', '.jpeg', '.webp', '.mp4', '.webm', '.mov')):
                return False
        return True
    txt = (msg.get('content') or '').strip().lower()
    if any(dom in txt for dom in ('tenor.com', 'giphy.com', 'klipy.com')) and '.png' not in txt and '.jpg' not in txt:
        return True
    return not any(ext in txt for ext in ('.png', '.jpg', '.jpeg', '.webp', '.mp4', '.webm', '.mov'))


async def _fetch_p100_media_parts(msgs: list, max_media: int = 5):
    """Mesaj listelerindeki screenshot ve kısa videoları Gemini Vision için indirir. (parts, media_urls) döner."""
    parts = []
    urls = []
    seen = set()

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as dl:
        for mo in msgs:
            for att in (mo.get('attachments') or []):
                if len(parts) >= max_media:
                    break
                u = att.get('url') or att.get('proxy_url')
                pu = att.get('proxy_url') or u
                if not u or u in seen:
                    continue
                seen.add(u)
                fn = str(att.get('filename') or 'proof').lower()
                ct = str(att.get('content_type') or '').lower().split(';')[0].strip()
                size = int(att.get('size') or 0)

                is_video = ct.startswith('video/') or fn.endswith(('.mp4', '.webm', '.mov'))
                is_img = (ct.startswith('image/') and ct != 'image/gif') or fn.endswith(('.png', '.jpg', '.jpeg', '.webp'))

                if is_video:
                    if size and size > P100_MAX_VIDEO_BYTES:
                        continue
                    try:
                        r = await dl.get(u)
                        rct = (r.headers.get('content-type') or ct or 'video/mp4').split(';')[0].strip().lower()
                        if r.status_code == 200 and len(r.content) <= P100_MAX_VIDEO_BYTES:
                            mime = rct if rct.startswith('video/') else 'video/mp4'
                            parts.append({'inlineData': {'mimeType': mime, 'data': base64.b64encode(r.content).decode('ascii')}})
                            urls.append(u)
                    except Exception as ve:
                        logging.warning(f"[P100 AI] Video indirme hatası ({fn}): {ve}")
                elif is_img:
                    fetch_url = pu or u
                    if size and size > 750 * 1024:
                        # 750KB üstü PNG/JPG görselleri Discord proxy üzerinden keskin WebP'ye küçült (toplam payload şişmesin)
                        sep = '&' if '?' in fetch_url else '?'
                        fetch_url = f"{fetch_url}{sep}width=1600&height=900&format=webp"
                    try:
                        r = await dl.get(fetch_url)
                        if r.status_code != 200 or len(r.content) > 2 * 1024 * 1024:
                            sep = '&' if '?' in (pu or u) else '?'
                            r = await dl.get(f"{(pu or u)}{sep}width=1280&height=720&format=webp")
                        if r.status_code == 200 and len(r.content) <= AI_MAX_IMAGE_BYTES:
                            rct = (r.headers.get('content-type') or '').split(';')[0].strip().lower()
                            mime = rct if rct in ('image/png', 'image/jpeg', 'image/webp') else 'image/webp'
                            parts.append({'inlineData': {'mimeType': mime, 'data': base64.b64encode(r.content).decode('ascii')}})
                            urls.append(u)
                    except Exception as ie:
                        logging.warning(f"[P100 AI] Görsel indirme hatası ({fn}): {ie}")

    return parts, urls


async def _analyze_p100_with_gemini(media_parts: list, user_note: str = '') -> dict:
    if not GEMINI_API_KEY or not media_parts:
        return {}

    req_parts = list(media_parts)
    prompt_txt = "Gönderilen P100 kanıt görsellerini/videosunu kurallara göre incele ve JSON döndür."
    if user_note:
        prompt_txt += f"\nKullanıcının mesaj notu: {user_note[:300]}"
    req_parts.append({'text': prompt_txt})

    payload = {
        'systemInstruction': {'parts': [{'text': P100_VISION_SYSTEM_PROMPT}]},
        'contents': [{'role': 'user', 'parts': req_parts}],
        'generationConfig': {
            'temperature': 0.1,
            'maxOutputTokens': 1024,
            'responseMimeType': 'application/json'
        }
    }

    async with httpx.AsyncClient(timeout=45.0) as ai_client:
        for model_name in GEMINI_MODELS:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
            for attempt in range(2):
                try:
                    resp = await ai_client.post(url, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        cands = data.get('candidates') or []
                        if cands:
                            raw_txt = ''.join(
                                p.get('text', '')
                                for p in (cands[0].get('content', {}).get('parts') or [])
                                if p.get('text') and not p.get('thought')
                            ).strip()
                            if raw_txt:
                                clean_json = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_txt, flags=re.IGNORECASE).strip()
                                parsed = json.loads(clean_json)
                                if isinstance(parsed, dict) and parsed.get('verdict'):
                                    parsed['_model'] = model_name
                                    return parsed
                        break
                    elif resp.status_code in (429, 503):
                        break
                    else:
                        logging.warning(f"[P100 AI] {model_name} HTTP {resp.status_code}: {resp.text[:180]}")
                        break
                except Exception as e:
                    logging.warning(f"[P100 AI] {model_name} attempt {attempt+1} err: {e}")
                    await asyncio.sleep(0.6)

    return {}


async def _process_p100_user_queue(user_id: str, http_client: httpx.AsyncClient):
    await asyncio.sleep(3.5)
    buf = p100_user_buffers.get(user_id)
    if not buf or not buf.get('msgs'):
        return

    msgs = list(buf['msgs'])
    latest_msg = msgs[-1]
    latest_mid = str(latest_msg.get('id', ''))
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}

    # Kullanıcının güncel rollerini kontrol et (zaten Prestij 100 aldıysa atla)
    try:
        m_resp = await http_client.get(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{user_id}",
            headers=headers,
            timeout=10.0
        )
        if m_resp.status_code == 200:
            roles_now = [str(r) for r in (m_resp.json().get('roles') or [])]
            if P100_ROLE_ID in roles_now:
                p100_user_buffers.pop(user_id, None)
                return
    except Exception:
        pass

    media_parts, media_urls = await _fetch_p100_media_parts(msgs, max_media=5)
    if not media_parts:
        p100_user_buffers.pop(user_id, None)
        return

    combined_notes = ' | '.join((m.get('content') or '').strip() for m in msgs if (m.get('content') or '').strip())
    result = await _analyze_p100_with_gemini(media_parts, combined_notes)
    if not result:
        logging.warning(f"[P100 AI] Gemini sonuç üretemedi (user={user_id})")
        jump_url = f"https://discord.com/channels/{GUILD_ID}/{P100_CHANNEL_ID}/{latest_mid}"
        try:
            await http_client.put(
                f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages/{latest_mid}/reactions/%E2%8F%B3/@me",
                headers=headers, timeout=6.0
            )
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers=headers,
                json={
                    'embeds': [{
                        'title': '⚠️ P100 AI Yanıt Veremedi (Manuel Kontrol)',
                        'color': 0xf59e0b,
                        'description': f"<@{user_id}> kullanıcısının P100 başvurusu analiz edilirken AI zaman aşımına/kotaya takıldı.\n**Mesaj:** [Kanalda Gör]({jump_url})",
                        'timestamp': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
                    }],
                    'components': [{
                        'type': 1,
                        'components': [
                            {'type': 2, 'style': 3, 'label': '✅ Onayla & P100 Ver', 'custom_id': f'p100_approve_{user_id}_{P100_CHANNEL_ID}_{latest_mid}'},
                            {'type': 2, 'style': 4, 'label': '❌ Reddet', 'custom_id': f'p100_reject_{user_id}_{P100_CHANNEL_ID}_{latest_mid}'},
                            {'type': 2, 'style': 2, 'label': '🗑️ Reddet & Mesajı Sil', 'custom_id': f'p100_delete_{user_id}_{P100_CHANNEL_ID}_{latest_mid}'}
                        ]
                    }]
                },
                timeout=10.0
            )
        except Exception as log_e:
            logging.warning(f"[P100 AI] Hata logu gönderilemedi: {log_e}")
        return

    verdict = str(result.get('verdict', '')).upper().strip()
    char_name = str(result.get('character_name') or 'Bilinmiyor').strip()[:60]
    ign = str(result.get('in_game_name') or 'Bilinmiyor').strip()[:60]
    counts = result.get('item_counts_observed') or []
    counts_str = ', '.join(str(x) for x in counts[:14]) if counts else 'Okunamadı'
    user_msg = str(result.get('user_message_tr') or '').strip()
    cheat_detail = str(result.get('cheat_risk_detail') or '').strip()
    wrong_tab = str(result.get('opened_wrong_inventory_tab') or 'NONE').upper()
    model_used = result.get('_model', 'gemini')
    jump_url = f"https://discord.com/channels/{GUILD_ID}/{P100_CHANNEL_ID}/{latest_mid}"

    if verdict == 'APPROVED':
        p100_user_buffers.pop(user_id, None)
        role_resp = await http_client.put(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{user_id}/roles/{P100_ROLE_ID}",
            headers={**headers, 'X-Audit-Log-Reason': f'AI P100 Dogrulamasi ({char_name})'},
            timeout=10.0
        )
        if role_resp.status_code in (200, 204):
            try:
                await http_client.put(
                    f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages/{latest_mid}/reactions/%E2%9C%85/@me",
                    headers=headers, timeout=6.0
                )
            except Exception:
                pass

            reply_txt = f"✅ Tebrikler <@{user_id}>! **{char_name}** (`{ign}`) P100 kanıtın doğrulandı, **Prestij 100** rolün verildi!"
            await http_client.post(
                f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages",
                headers=headers,
                json={
                    'content': reply_txt,
                    'message_reference': {'message_id': latest_mid, 'fail_if_not_exists': False},
                    'allowed_mentions': {'users': [user_id], 'roles': []}
                },
                timeout=10.0
            )
            log_embed = {
                'title': '💯 P100 Rolü Otomatik Verildi',
                'color': 0x22c55e,
                'description': f"<@{user_id}> kullanıcısına **Prestij 100** rolü verildi.",
                'fields': [
                    {'name': 'Karakter', 'value': char_name, 'inline': True},
                    {'name': 'Oyun İçi Nick', 'value': f"`{ign}`", 'inline': True},
                    {'name': 'Envanter Adetleri', 'value': f"`{counts_str}`", 'inline': False},
                    {'name': 'Başvuru Linki', 'value': f"[Mesaja Git]({jump_url})", 'inline': True},
                ],
                'footer': {'text': f'Egeva AI P100 Denetçisi ({model_used})'},
                'timestamp': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            }
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers=headers,
                json={'embeds': [log_embed]},
                timeout=10.0
            )
        else:
            logging.error(f"[P100 AI] Rol atama başarısız (HTTP {role_resp.status_code}): {role_resp.text[:150]}")
        return

    if verdict == 'CHEAT_SUSPECT':
        p100_user_buffers.pop(user_id, None)
        try:
            await http_client.put(
                f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages/{latest_mid}/reactions/%E2%9A%A0%EF%B8%8F/@me",
                headers=headers, timeout=6.0
            )
        except Exception:
            pass

        await http_client.post(
            f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages",
            headers=headers,
            json={
                'content': f"🔎 <@{user_id}>, P100 başvurun güvenlik ve tutarlılık kontrolü için yetkililere iletildi. İncelendikten sonra buradan dönüş yapılacak.",
                'message_reference': {'message_id': latest_mid, 'fail_if_not_exists': False},
                'allowed_mentions': {'users': [user_id]}
            },
            timeout=10.0
        )

        links_txt = '\n'.join(f"• [Kanıt {idx+1}]({u})" for idx, u in enumerate(media_urls[:4])) or '-'
        sus_embed = {
            'title': '🚨 Şüpheli P100 Başvurusu (Manuel İnceleme)',
            'color': 0xf59e0b,
            'description': f"**Başvuran:** <@{user_id}>\n**Karakter:** {char_name} (`{ign}`)\n**Mesaj:** [Kanalda Gör]({jump_url})",
            'fields': [
                {'name': '⚠️ Yapay Zeka Bulgusu', 'value': (cheat_detail or user_msg or 'Hile / tekdüze sayı / montaj şüphesi.')[:900], 'inline': False},
                {'name': 'Okunan Envanter Sayıları', 'value': f"`{counts_str}`", 'inline': False},
                {'name': 'Ekler', 'value': links_txt, 'inline': False}
            ],
            'footer': {'text': f'Egeva AI Anti-Hile ({model_used})'},
            'timestamp': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        }
        if media_urls:
            sus_embed['image'] = {'url': media_urls[0]}

        review_components = [{
            'type': 1,
            'components': [
                {'type': 2, 'style': 3, 'label': '✅ Onayla & P100 Ver', 'custom_id': f'p100_approve_{user_id}_{P100_CHANNEL_ID}_{latest_mid}'},
                {'type': 2, 'style': 4, 'label': '❌ Reddet', 'custom_id': f'p100_reject_{user_id}_{P100_CHANNEL_ID}_{latest_mid}'},
                {'type': 2, 'style': 2, 'label': '🗑️ Reddet & Mesajı Sil', 'custom_id': f'p100_delete_{user_id}_{P100_CHANNEL_ID}_{latest_mid}'}
            ]
        }]
        await http_client.post(
            f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
            headers=headers,
            json={'embeds': [sus_embed], 'components': review_components},
            timeout=10.0
        )
        return

    # Eksik / Tutarsız / Yanlış Sekme durumları
    try:
        await http_client.put(
            f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages/{latest_mid}/reactions/%E2%9A%A0%EF%B8%8F/@me",
            headers=headers, timeout=6.0
        )
    except Exception:
        pass

    if verdict == 'MISSING_INVENTORY':
        if wrong_tab == 'PERKS':
            p100_user_buffers.pop(user_id, None)
            reason_line = (
                f"⚠️ <@{user_id}>, **Avantajlar (Perks)** sekmesini atmışsın; orada eşya/eklenti sayıları gözükmüyor.\n"
                "Lütfen **Dizilim > Envanter > Eklentiler** (veya **Eşyalar**) sekmesini eşya adetleri net gözükecek şekilde **Kan Ağı** görselinle birlikte at."
            )
        else:
            reason_line = (
                f"⚠️ <@{user_id}>, **Kan Ağı (100)** kısmı görünüyor ama **Dizilim > Envanter (Eklentiler veya Eşyalar)** ekranın eksik!\n"
                "Sadece eksik olan Envanter ekran görüntüsünü *(sağ üst nickin görünecek şekilde)* hemen aşağıya atarsan ikisini birleştirip onaylayabilirim."
            )
            # Geçerli Kan Ağı mesajını 15 dk sakla ki ikinci fotoğrafta otomatik tamamlasın
            p100_user_buffers[user_id] = {'msgs': [msgs[-1]], 'ts': time.time()}
    elif verdict == 'MISSING_BLOODWEB':
        reason_line = (
            f"⚠️ <@{user_id}>, **Envanter/Dizilim** kısmı görünüyor ama **Kan Ağı (`KAN AĞI SEVİYESİ 50` + `100` rozeti)** ekranın eksik!\n"
            "Sadece Kan Ağı ekran görüntünü hemen aşağıya atarsan ikisini birleştirip rolünü verebilirim."
        )
        p100_user_buffers[user_id] = {'msgs': [msgs[-1]], 'ts': time.time()}
    elif verdict == 'INCONSISTENT':
        p100_user_buffers.pop(user_id, None)
        reason_line = f"❌ <@{user_id}>, gönderdiğin görsellerdeki karakter adı veya sağ üstteki hesap/bakiye bilgileri birbiriyle uyuşmuyor. Aynı karaktere ait temiz **Kan Ağı** ve **Envanter** görüntülerini tekrar at."
    else:
        p100_user_buffers.pop(user_id, None)
        if wrong_tab == 'PERKS':
            reason_line = (
                f"⚠️ <@{user_id}>, Envanterde **Avantajlar (Perks)** yerine **Eklentiler** veya **Eşyalar** sekmesini açmalısın *(eşya sayıları gözükmeli)* ve **Kan Ağı (100)** ekranını da eklemelisin."
            )
        elif wrong_tab == 'COSMETICS':
            reason_line = f"⚠️ <@{user_id}>, **Özelleştirmeler (Kostüm)** sekmesi yerine hem **Kan Ağı (100)** hem de **Dizilim > Envanter (Eklentiler/Eşyalar)** ekranlarını atman gerekiyor."
        else:
            reason_line = user_msg or f"⚠️ <@{user_id}>, **Prestij 100** rolü için aynı karaktere ait **1) Kan Ağı (100)** ve **2) Dizilim > Envanter (Eklentiler veya Eşyalar)** ekran görüntülerinin ikisini birden atman gerekiyor."

    await http_client.post(
        f"https://discord.com/api/v10/channels/{P100_CHANNEL_ID}/messages",
        headers=headers,
        json={
            'content': reason_line[:1900],
            'message_reference': {'message_id': latest_mid, 'fail_if_not_exists': False},
            'allowed_mentions': {'users': [user_id], 'roles': []}
        },
        timeout=10.0
    )


async def handle_p100_submission(msg: dict, http_client: httpx.AsyncClient):
    if str(msg.get('channel_id', '')) != P100_CHANNEL_ID:
        return
    author = msg.get('author') or {}
    if author.get('bot') or msg.get('webhook_id'):
        return
    user_id = str(author.get('id', ''))
    if not user_id:
        return

    # Zaten Prestij 100 rolüne sahip olanların muhabbetine veya paylaşımına müdahale etme
    member_roles = [str(r) for r in ((msg.get('member') or {}).get('roles') or [])]
    if P100_ROLE_ID in member_roles:
        return

    # Sadece gerçek görsel/video içeren mesajları değerlendir (normal sohbete/GIF'lere karışma)
    if _is_pure_gif_or_link_only_p100(msg):
        return

    now = time.time()
    buf = p100_user_buffers.get(user_id)
    if buf and (now - buf.get('ts', 0)) <= P100_BUFFER_TTL:
        buf['msgs'].append(msg)
        buf['msgs'] = buf['msgs'][-4:]
        buf['ts'] = now
    else:
        p100_user_buffers[user_id] = {'msgs': [msg], 'ts': now}

    old_task = p100_debounce_tasks.get(user_id)
    if old_task and not old_task.done():
        old_task.cancel()

    async def _runner():
        try:
            await _process_p100_user_queue(user_id, http_client)
        except asyncio.CancelledError:
            pass
        except Exception as pe:
            logging.error(f"[P100 AI] İşlem hatası ({user_id}): {pe}")

    p100_debounce_tasks[user_id] = asyncio.create_task(_runner())


# =============================================================================
# --- KURUCUYA ÖZEL AI KOMUTAN (SADECE OWNER_USER_ID = 982357125672095774) ---
# =============================================================================

owner_cmd_memory = defaultdict(lambda: deque(maxlen=6))
guest_chat_memory = defaultdict(lambda: deque(maxlen=6))

# Ege'nin sohbet/soru-cevap izni verdiği kullanıcılar + Kalıcı Uzun Süreli İnsan Hafızası (egeva.tr + yerel yedek)
BOT_MEMORY_URL = os.environ.get('BOT_MEMORY_URL', 'https://egeva.tr/api/bot_memory.php')
BOT_DM_LOGS_URL = os.environ.get('BOT_DM_LOGS_URL', 'https://egeva.tr/api/bot_dm_logs.php')
AI_ALLOWED_USERS_FILE = os.path.join(BASE_DIR, 'owner_ai_allowed_users.json')
AI_MEMORY_FILE = os.path.join(BASE_DIR, 'owner_ai_memory.json')
ai_guest_rate_tracker = defaultdict(deque)  # user_id -> deque[timestamps]
ai_guest_limit_notice_ts = {}               # user_id -> last limit warning ts
_last_mem_sync_ts = 0.0
AI_GUEST_COOLDOWN_SEC = 8.0
AI_GUEST_WINDOW_SEC = 600.0
AI_GUEST_MAX_PER_WINDOW = 15

_DEFAULT_ALLOWED_USERS = {
    '398238951753908225': 'C',
    '1485365548941578411': '50',
}
_DEFAULT_LONG_TERM_MEMORY = {
    'global': [],
    'users': {
        '398238951753908225': {
            'name': 'C (mehmeet)',
            'facts': [
                "En sevdiği GIF: https://klipy.com/gifs/cat-ai-28 (şeftali/elma yiyen turuncu yavru kedi GIF'i — en sevdiği gifi istediğinde birebir https://klipy.com/gifs/cat-ai-28 linkini gönder!)"
            ],
        }
    }
}


def _load_ai_allowed_users() -> dict:
    base = dict(_DEFAULT_ALLOWED_USERS)
    try:
        if os.path.exists(AI_ALLOWED_USERS_FILE):
            with open(AI_ALLOWED_USERS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if str(k).isdigit()}
    except Exception as e:
        logging.warning(f"[OwnerCmd] ai_allowed_users load err: {e}")
    return base


def _load_ai_memory_local() -> dict:
    base = {
        'global': list(_DEFAULT_LONG_TERM_MEMORY['global']),
        'users': {
            k: {'name': v['name'], 'facts': list(v['facts'])}
            for k, v in _DEFAULT_LONG_TERM_MEMORY['users'].items()
        }
    }
    try:
        if os.path.exists(AI_MEMORY_FILE):
            with open(AI_MEMORY_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict):
                if isinstance(data.get('global'), list):
                    base['global'] = [str(x).strip() for x in data['global'] if str(x).strip()][:80]
                if isinstance(data.get('users'), dict):
                    for uid, ent in data['users'].items():
                        suid = str(uid)
                        if suid.isdigit() and isinstance(ent, dict):
                            base['users'][suid] = {
                                'name': str(ent.get('name') or ''),
                                'facts': [str(x).strip() for x in (ent.get('facts') or []) if str(x).strip()][:30]
                            }
    except Exception as e:
        logging.warning(f"[OwnerCmd] ai_memory local load err: {e}")
    return base


def _load_ai_dm_allowed_local() -> dict:
    try:
        if os.path.exists(AI_MEMORY_FILE):
            with open(AI_MEMORY_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get('dm_allowed_users'), dict):
                return {str(k): str(v) for k, v in data['dm_allowed_users'].items() if str(k).isdigit()}
    except Exception:
        pass
    return {}


ai_chat_allowed_users = _load_ai_allowed_users()
ai_dm_allowed_users = _load_ai_dm_allowed_local()
ai_long_term_memory = _load_ai_memory_local()


def _save_ai_allowed_users():
    try:
        with open(AI_ALLOWED_USERS_FILE, 'w', encoding='utf-8') as f:
            json.dump(ai_chat_allowed_users, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.warning(f"[OwnerCmd] ai_allowed_users save err: {e}")
    _save_ai_memory_local()


def _save_ai_memory_local():
    try:
        with open(AI_MEMORY_FILE, 'w', encoding='utf-8') as f:
            json.dump({
                'allowed_users': ai_chat_allowed_users,
                'dm_allowed_users': ai_dm_allowed_users,
                'global': ai_long_term_memory.get('global', []),
                'users': ai_long_term_memory.get('users', {}),
            }, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.warning(f"[OwnerCmd] ai_memory local save err: {e}")


async def _push_ai_memory_to_remote(http_client: httpx.AsyncClient):
    """Hafıza + sohbet/DM izin listesini egeva.tr sunucusuna kalıcı kaydeder (Render restart/deploy'da sıfırlanmaz!)."""
    _save_ai_memory_local()
    payload = {
        'data': {
            'allowed_users': dict(ai_chat_allowed_users),
            'dm_allowed_users': dict(ai_dm_allowed_users),
            'global': list(ai_long_term_memory.get('global', []))[:80],
            'users': dict(ai_long_term_memory.get('users', {})),
        }
    }
    for attempt in range(3):
        try:
            r = await http_client.post(
                BOT_MEMORY_URL,
                headers={'X-Bot-Proxy-Key': LEVELS_BOT_KEY, 'Content-Type': 'application/json'},
                json=payload,
                timeout=10.0
            )
            if r.status_code == 200:
                logging.info("[AIMemory] Remote memory synced to egeva.tr")
                return
            if r.status_code == 503 and attempt < 2:
                await asyncio.sleep(1.0)
                continue
            logging.warning(f"[AIMemory] Remote push HTTP {r.status_code}")
            return
        except Exception as e:
            if attempt < 2:
                await asyncio.sleep(1.0)
            else:
                logging.warning(f"[AIMemory] Remote push err: {e}")


async def _sync_ai_memory_from_remote(http_client: httpx.AsyncClient):
    """egeva.tr'deki kalıcı hafızayı, sohbet ve DM izin listelerini çeker."""
    global _last_mem_sync_ts
    for attempt in range(3):
        try:
            r = await http_client.get(
                BOT_MEMORY_URL,
                headers={'X-Bot-Proxy-Key': LEVELS_BOT_KEY},
                timeout=10.0
            )
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    if isinstance(data.get('allowed_users'), dict):
                        ai_chat_allowed_users.clear()
                        for k, v in data['allowed_users'].items():
                            if str(k).isdigit():
                                ai_chat_allowed_users[str(k)] = str(v)
                    if isinstance(data.get('dm_allowed_users'), dict):
                        ai_dm_allowed_users.clear()
                        for k, v in data['dm_allowed_users'].items():
                            if str(k).isdigit():
                                ai_dm_allowed_users[str(k)] = str(v)
                    if isinstance(data.get('global'), list):
                        ai_long_term_memory['global'] = [str(x).strip() for x in data['global'] if str(x).strip()][:80]
                    if isinstance(data.get('users'), dict):
                        loaded_users = {}
                        for k, ent in data['users'].items():
                            if str(k).isdigit() and isinstance(ent, dict):
                                loaded_users[str(k)] = {
                                    'name': str(ent.get('name') or ''),
                                    'facts': [str(x).strip() for x in (ent.get('facts') or []) if str(x).strip()][:30]
                                }
                        ai_long_term_memory['users'] = loaded_users
                    if isinstance(data.get('firebase_api_key'), str) and data['firebase_api_key'].strip():
                        global FIREBASE_WEB_API_KEY
                        FIREBASE_WEB_API_KEY = data['firebase_api_key'].strip()
                    _last_mem_sync_ts = time.time()
                    _save_ai_allowed_users()
                    logging.info(
                        f"🧠 [AIMemory] Bulut hafıza yüklendi: {len(ai_chat_allowed_users)} sohbet izni, "
                        f"{len(ai_dm_allowed_users)} DM izni, {len(ai_long_term_memory.get('global', []))} genel + "
                        f"{len(ai_long_term_memory.get('users', {}))} kişi hafızası."
                    )
                return
            if r.status_code == 503 and attempt < 2:
                await asyncio.sleep(1.0)
                continue
            return
        except Exception as e:
            if attempt < 2:
                await asyncio.sleep(1.0)
            else:
                logging.warning(f"[AIMemory] Remote sync err (yerel/varsayılan kullanılacak): {e}")


BOT_DM_LOGS_FILE = os.path.join(BASE_DIR, 'bot_dm_logs.json')
FIREBASE_WEB_API_KEY = os.environ.get('FIREBASE_API_KEY', '').strip()
_owner_token_cache = {}  # token -> expiry_ts


def _load_bot_dm_logs_local() -> dict:
    try:
        if os.path.exists(BOT_DM_LOGS_FILE):
            with open(BOT_DM_LOGS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get('conversations'), dict):
                return data['conversations']
    except Exception:
        pass
    return {}


bot_dm_conversations = _load_bot_dm_logs_local()


def _save_bot_dm_logs_local():
    try:
        with open(BOT_DM_LOGS_FILE, 'w', encoding='utf-8') as f:
            json.dump({'conversations': bot_dm_conversations}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _append_bot_dm_local(user_id: str, username: str, display_name: str, avatar_url: str, direction: str, content: str, source: str = '', ts_val: int = 0):
    uid = re.sub(r'[^0-9]', '', str(user_id or ''))
    txt = str(content or '').strip()[:2000]
    if not uid or not txt:
        return
    now_i = int(ts_val) if ts_val else int(time.time())
    conv = bot_dm_conversations.get(uid) or {
        'user_id': uid,
        'username': '',
        'display_name': '',
        'avatar_url': '',
        'last_ts': 0,
        'messages': [],
    }
    if username:
        conv['username'] = str(username)[:80]
    if display_name:
        conv['display_name'] = str(display_name)[:80]
    if avatar_url:
        conv['avatar_url'] = str(avatar_url)[:320]
    conv.setdefault('messages', []).append({
        'id': f"dm_{now_i}_{random.randint(1000, 9999)}",
        'direction': 'out' if direction == 'out' else 'in',
        'content': txt,
        'source': str(source or '')[:40],
        'ts': now_i,
        'iso': datetime.datetime.fromtimestamp(now_i, tz=datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    })
    if len(conv['messages']) > 120:
        conv['messages'] = conv['messages'][-120:]
    conv['last_ts'] = max(int(conv.get('last_ts') or 0), now_i)
    bot_dm_conversations[uid] = conv
    _save_bot_dm_logs_local()


async def _verify_owner_firebase_token(auth_header: str) -> tuple:
    if not auth_header or not auth_header.lower().startswith('bearer '):
        return False, 'Oturum anahtarı eksik.'
    token = auth_header[7:].strip()
    if not token:
        return False, 'Geçersiz oturum anahtarı.'
    now_t = time.time()
    cached_exp = _owner_token_cache.get(token, 0.0)
    if cached_exp > now_t:
        return True, 'ok'
    try:
        async with httpx.AsyncClient(timeout=10.0) as cli:
            if not FIREBASE_WEB_API_KEY:
                await _sync_ai_memory_from_remote(cli)
            if not FIREBASE_WEB_API_KEY:
                return False, 'Firebase doğrulama anahtarı henüz yüklenmedi, birkaç saniye sonra tekrar dene.'
            r = await cli.post(
                f"https://identitytoolkit.googleapis.com/v1/accounts:lookup?key={urllib.parse.quote(FIREBASE_WEB_API_KEY)}",
                json={'idToken': token}
            )
            if r.status_code != 200:
                return False, 'Firebase oturum doğrulaması başarısız.'
            users = (r.json().get('users') or [])
            if not users:
                return False, 'Kullanıcı bulunamadı.'
            u = users[0]
            uid = str(u.get('localId') or '')
            email = str(u.get('email') or '').lower()
            if uid == 'in00fAzNf1Wvhxp13Ekv14weFu83' or email == 'egernn17@gmail.com':
                _owner_token_cache[token] = now_t + 300.0
                if len(_owner_token_cache) > 50:
                    _owner_token_cache.clear()
                return True, 'ok'
            return False, 'Bu panel sadece Kurucu (Owner) erişimine açıktır.'
    except Exception as e:
        return False, f'Doğrulama hatası: {e}'


async def handle_bot_dms_api(request):
    """Egeva Admin masaüstü uygulaması için sıfır-503 canlı Bot DM izleme & izin API'si."""
    cors_hdrs = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    }
    if request.method == 'OPTIONS':
        return web.Response(status=204, headers=cors_hdrs)

    ok_auth, auth_msg = await _verify_owner_firebase_token(request.headers.get('Authorization', ''))
    if not ok_auth:
        return web.json_response({'error': auth_msg}, status=403, headers=cors_hdrs)

    if request.method == 'GET':
        convs = sorted(
            bot_dm_conversations.values(),
            key=lambda x: int(x.get('last_ts') or 0),
            reverse=True
        )
        return web.json_response({
            'ok': True,
            'conversations': convs,
            'dm_allowed_users': dict(ai_dm_allowed_users),
            'chat_allowed_users': dict(ai_chat_allowed_users),
        }, headers=cors_hdrs)

    if request.method == 'POST':
        try:
            body = await request.json()
        except Exception:
            return web.json_response({'error': 'Geçersiz JSON'}, status=400, headers=cors_hdrs)
        action = str((body or {}).get('action') or '')

        if action == 'toggle_dm_allow':
            uid = re.sub(r'[^0-9]', '', str(body.get('user_id') or ''))
            if not uid:
                return web.json_response({'error': 'Geçersiz Discord ID'}, status=400, headers=cors_hdrs)
            allow = bool(body.get('allow'))
            name = str(body.get('name') or '').strip()
            async with httpx.AsyncClient(timeout=10.0) as cli:
                if allow:
                    if not name or name == uid:
                        try:
                            mr = await cli.get(
                                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                                headers={'Authorization': f'Bot {BOT_TOKEN}'}
                            )
                            if mr.status_code == 200:
                                md = mr.json()
                                mu = md.get('user') or {}
                                name = md.get('nick') or mu.get('global_name') or mu.get('username') or uid
                        except Exception:
                            pass
                    ai_dm_allowed_users[uid] = (name or uid)[:80]
                else:
                    ai_dm_allowed_users.pop(uid, None)
                _save_ai_memory_local()
                asyncio.create_task(_push_ai_memory_to_remote(cli))
            return web.json_response({'ok': True, 'dm_allowed_users': dict(ai_dm_allowed_users)}, headers=cors_hdrs)

        if action == 'send_dm':
            uid = re.sub(r'[^0-9]', '', str(body.get('user_id') or ''))
            text = str(body.get('content') or '').strip()[:1950]
            name = str(body.get('name') or '').strip()
            if not uid or not text:
                return web.json_response({'error': 'user_id ve content gerekli'}, status=400, headers=cors_hdrs)
            d_hdrs = {'Authorization': f'Bot {BOT_TOKEN}', 'Content-Type': 'application/json'}
            async with httpx.AsyncClient(timeout=12.0) as cli:
                op = await cli.post("https://discord.com/api/v10/users/@me/channels", headers=d_hdrs, json={'recipient_id': uid})
                if op.status_code not in (200, 201):
                    return web.json_response({'error': f'DM kanalı açılamadı (HTTP {op.status_code})'}, status=502, headers=cors_hdrs)
                dm_cid = str(op.json().get('id') or '')
                sd = await cli.post(f"https://discord.com/api/v10/channels/{dm_cid}/messages", headers=d_hdrs, json={'content': text})
                if sd.status_code == 403:
                    return web.json_response({'error': 'Kullanıcının DM kutusu kapalı.'}, status=403, headers=cors_hdrs)
                if sd.status_code not in (200, 201):
                    return web.json_response({'error': f'DM gönderilemedi (HTTP {sd.status_code})'}, status=502, headers=cors_hdrs)
                _append_bot_dm_local(uid, '', name, '', 'out', text, 'admin_panel')
            return web.json_response({'ok': True}, headers=cors_hdrs)

        if action == 'clear_conversation':
            uid = re.sub(r'[^0-9]', '', str(body.get('user_id') or ''))
            if uid and uid in bot_dm_conversations:
                bot_dm_conversations.pop(uid, None)
                _save_bot_dm_logs_local()
            return web.json_response({'ok': True}, headers=cors_hdrs)

        return web.json_response({'error': 'Bilinmeyen işlem'}, status=400, headers=cors_hdrs)

    return web.json_response({'error': 'Method not allowed'}, status=405, headers=cors_hdrs)


async def _log_bot_dm_to_remote(http_client: httpx.AsyncClient, user_id: str, username: str, display_name: str, avatar_url: str, direction: str, content: str, source: str = ''):
    """Bot ile yapılan DM konuşmalarını hem Render RAM/disk'e hem de yedek olarak egeva.tr'ye kaydeder."""
    if not user_id or not str(content or '').strip():
        return
    now_i = int(time.time())
    _append_bot_dm_local(user_id, username, display_name, avatar_url, direction, content, source, now_i)
    payload = {
        'user_id': str(user_id),
        'username': str(username or '')[:80],
        'display_name': str(display_name or '')[:80],
        'avatar_url': str(avatar_url or '')[:320],
        'direction': 'out' if direction == 'out' else 'in',
        'content': str(content)[:2000],
        'source': str(source or '')[:40],
        'ts': now_i,
    }
    for attempt in range(2):
        try:
            r = await http_client.post(
                BOT_DM_LOGS_URL,
                headers={'X-Bot-Proxy-Key': LEVELS_BOT_KEY, 'Content-Type': 'application/json'},
                json=payload,
                timeout=8.0
            )
            if r.status_code == 200:
                return
            if r.status_code == 503 and attempt < 1:
                await asyncio.sleep(1.0)
                continue
            return
        except Exception:
            return


def _add_ai_memory_fact(target_uid: str, fact: str, name: str = '') -> bool:
    """Kalıcı hafızaya yeni bilgi ekler; aynı konudaki (ör. 'En sevdiği GIF:') eski bilgiyi otomatik günceller."""
    clean_fact = re.sub(r'\s+', ' ', str(fact or '').strip())[:300]
    if not clean_fact:
        return False
    low_fact = clean_fact.lower()
    prefix = ''
    if ':' in clean_fact and clean_fact.index(':') <= 32:
        prefix = clean_fact[:clean_fact.index(':') + 1].strip().lower()

    if target_uid == 'global':
        glist = ai_long_term_memory.setdefault('global', [])
        for i, old in enumerate(glist):
            if old.lower() == low_fact:
                return False
            if prefix and old.lower().startswith(prefix):
                glist[i] = clean_fact
                return True
        glist.append(clean_fact)
        if len(glist) > 80:
            del glist[:-80]
        return True

    suid = str(target_uid)
    if not suid.isdigit():
        return False
    users_map = ai_long_term_memory.setdefault('users', {})
    ent = users_map.setdefault(suid, {'name': str(name or ''), 'facts': []})
    if name:
        ent['name'] = str(name)[:80]
    flist = ent.setdefault('facts', [])
    for i, old in enumerate(flist):
        if old.lower() == low_fact:
            return False
        if prefix and old.lower().startswith(prefix):
            flist[i] = clean_fact
            return True
    flist.append(clean_fact)
    if len(flist) > 30:
        del flist[:-30]
    return True


def _remove_ai_memory_fact(target_uid: str, keyword: str) -> int:
    """Anahtar kelimeye uyan hafıza kayıtlarını siler."""
    kw = str(keyword or '').strip().lower()
    if not kw:
        return 0
    if target_uid == 'global':
        glist = ai_long_term_memory.get('global') or []
        kept = [x for x in glist if kw not in x.lower()]
        removed = len(glist) - len(kept)
        ai_long_term_memory['global'] = kept
        return removed
    suid = str(target_uid)
    ent = (ai_long_term_memory.get('users') or {}).get(suid)
    if not ent:
        return 0
    flist = ent.get('facts') or []
    kept = [x for x in flist if kw not in x.lower()]
    removed = len(flist) - len(kept)
    ent['facts'] = kept
    return removed


def _build_ai_memory_block(primary_uid: str, extra_uids: list, include_all_users: bool = False) -> str:
    """Gerçek insan hafızası bağlam metnini oluşturur."""
    lines = []
    glist = ai_long_term_memory.get('global') or []
    if glist:
        lines.append("Genel Sunucu Hafızası:")
        for gf in glist[-25:]:
            lines.append(f"  - {gf}")

    users_map = ai_long_term_memory.get('users') or {}
    shown = set()
    ordered_uids = []
    for u in [primary_uid] + list(extra_uids or []):
        su = str(u or '')
        if su and su.isdigit() and su not in shown and su in users_map:
            shown.add(su)
            ordered_uids.append(su)
    if include_all_users:
        for su in users_map.keys():
            if su not in shown:
                shown.add(su)
                ordered_uids.append(su)

    for su in ordered_uids[:25]:
        ent = users_map.get(su) or {}
        facts = ent.get('facts') or []
        if not facts:
            continue
        uname = ent.get('name') or ai_chat_allowed_users.get(su) or f"id={su}"
        lines.append(f"Kişi Hafızası — {uname} (id={su}):")
        for ftxt in facts[-20:]:
            lines.append(f"  - {ftxt}")

    return "\n".join(lines)

_TR_ASCII_MAP = str.maketrans('çğıöşüÇĞİÖŞÜ', 'cgiosuCGIOSU')
_GIF_TAG_RE = re.compile(r'\[GIF:\s*([^\]]+?)\]', re.IGNORECASE)
_MD_GIF_LINK_RE = re.compile(r'\[[^\]]*\]\((https?://(?:www\.|media\d*\.)?(?:tenor\.com|giphy\.com)/[^\s)]+)\)', re.IGNORECASE)
_RAW_GIF_URL_RE = re.compile(r'<?(https?://(?:www\.|media\d*\.)?(?:tenor\.com|giphy\.com)/[^\s<>)"\']+)>?', re.IGNORECASE)


async def _search_real_gif(query: str, http_client: httpx.AsyncClient) -> str:
    """Tenor ve Giphy üzerinden gerçekten çalışan (HTTP 200) canlı GIF URL'si bulur."""
    clean_q = re.sub(r'[^a-zA-Z0-9\s-]', ' ', str(query or '').translate(_TR_ASCII_MAP))
    words = [w for w in clean_q.lower().split() if w and w not in ('gif', 'gifs', 'at', 'gonder', 'bana', 'bir', 'tane', 'duzgun', 'calismiyo')]
    if not words:
        words = ['funny', 'cat']
    slug_variants = ['-'.join(words[:5])]
    if len(words) > 2:
        slug_variants.append('-'.join(words[:2]))

    ua_headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}

    # 1) Primary: Tenor canlı arama (/view/...-ID -> Discord native Tenor GIF oynatıcısı)
    for slug in slug_variants:
        try:
            r = await http_client.get(
                f"https://tenor.com/search/{urllib.parse.quote(slug)}-gifs",
                headers=ua_headers, follow_redirects=True, timeout=8.0
            )
            if r.status_code == 200:
                found = []
                seen = set()
                for m in re.finditer(r'/view/[a-zA-Z0-9-]+-\d{6,}', r.text):
                    path = m.group(0)
                    if path not in seen:
                        seen.add(path)
                        found.append(f"https://tenor.com{path}")
                        if len(found) >= 8:
                            break
                if found:
                    return random.choice(found[:6])
        except Exception as e:
            logging.debug(f"[GifSearch] Tenor err ({slug}): {e}")

    # 2) Fallback: Giphy canlı arama (direkt .gif linki)
    for slug in slug_variants:
        try:
            r = await http_client.get(
                f"https://giphy.com/search/{urllib.parse.quote(slug)}",
                headers=ua_headers, follow_redirects=True, timeout=8.0
            )
            if r.status_code == 200:
                found = []
                seen = set()
                for m in re.finditer(r'https://media\d?\.giphy\.com/media/[^"\'\s<>]+/giphy\.gif', r.text):
                    u = m.group(0)
                    if u not in seen:
                        seen.add(u)
                        found.append(u)
                        if len(found) >= 8:
                            break
                if found:
                    return random.choice(found[:6])
        except Exception as e:
            logging.debug(f"[GifSearch] Giphy err ({slug}): {e}")

    return ''


async def _resolve_gif_placeholders_and_urls(text: str, fallback_query: str, http_client: httpx.AsyncClient) -> str:
    """[GIF: ...] etiketlerini gerçek Tenor/Giphy GIF'iyle değiştirir ve AI'ın uydurduğu kırık (404) Tenor/Giphy linklerini canlı çalışan GIF ile düzeltir."""
    if not text:
        return text

    # 1) Markdown [metin](tenor/giphy) sarmasını aç (Discord markdown linkleri GIF olarak gömmez)
    out = _MD_GIF_LINK_RE.sub(r'\1', text)

    # 2) [GIF: arama terimi] etiketlerini gerçek GIF ile değiştir (en fazla 2 adet)
    tag_matches = list(_GIF_TAG_RE.finditer(out))
    for m in tag_matches[:2]:
        q = m.group(1).strip()
        real_url = await _search_real_gif(q or fallback_query, http_client)
        if real_url:
            out = out.replace(m.group(0), f"\n{real_url}\n", 1)
        else:
            out = out.replace(m.group(0), "", 1)

    # 3) AI'ın yine de doğrudan yazdığı tenor/giphy URL'lerini doğrula; 404/kırık ise slug'dan gerçek GIF bul!
    ua_headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
    url_matches = list(_RAW_GIF_URL_RE.finditer(out))
    checked = set()
    for m in url_matches[:2]:
        full_tok = m.group(0)
        url = m.group(1)
        if url in checked:
            continue
        checked.add(url)
        is_valid = False
        try:
            chk = await http_client.get(url, headers=ua_headers, follow_redirects=True, timeout=6.0)
            if chk.status_code == 200:
                if 'tenor.com/view/' in url.lower():
                    is_valid = ('media.tenor.com' in chk.text or 'media1.tenor.com' in chk.text)
                else:
                    is_valid = True
        except Exception:
            is_valid = False

        if is_valid:
            if full_tok != url:
                out = out.replace(full_tok, url, 1)
        else:
            slug_part = url.rstrip('/').split('/')[-1]
            slug_q = re.sub(r'-?gif-?\d*$', '', slug_part, flags=re.IGNORECASE).replace('-', ' ').strip()
            real_url = await _search_real_gif(slug_q or fallback_query, http_client)
            if real_url:
                out = out.replace(full_tok, real_url, 1)
            else:
                out = out.replace(full_tok, '', 1)

    return re.sub(r'\n{3,}', '\n\n', out).strip()


GUEST_AI_CHAT_SYSTEM_PROMPT = """Sen Ege'nin (Ege Eren / @egeva) Discord sunucusundaki yapay zeka asistanısın.
Şu an seninle konuşan kişi Ege DEĞİL; Ege'nin sana sadece sohbet ve soru-cevap izni verdiği bir sunucu üyesidir.

KURALLAR:
1. **KISA VE GERÇEK İNSAN GİBİ KONUŞ (EN ÖNEMLİ KURAL!):**
   - Normal bir insanın Discord'da yazdığı gibi **kısa, sade, doğal ve direkt** yaz!
   - Günlük muhabbet, şaka, GIF isteği veya kısa sorularda **EN FAZLA 1-2 KISA CÜMLE** yaz! (Ör. GIF isterse 4-8 kelimelik tek kısa cümle + GIF yeter.)
   - ASLA gereksiz uzatma, yapmacık övgü/yağcılık ("aşkım harika benzetme bayıldım bitanem enerjin süper...") veya 4-5 cümlelik uzun paragraflar YAZMA!
   - Sadece kullanıcı özellikle "detaylı anlat / uzun açıkla" derse birkaç cümle daha ekle.
2. GERÇEK İNSAN HAFIZASI & KAYITLI LİNK KURALI:
   - Sana verilen `KALICI HAFIZA BANKASI`'ndaki tüm bilgileri (en sevdiği GIF'ler, lakaplar, hobiler, şakalar, linkler) gerçekten hatırlayan bir insan gibi kullan!
   - Kullanıcının hafızasında kayıtlı bir favori GIF / özel link varsa (ör. `https://klipy.com/gifs/cat-ai-28`) ve kullanıcı "en sevdiğim gifi at / benim gifimi at / o gifi at" derse ASLA `[GIF: ...]` araması yapma veya başka Tenor GIF'i atma — hafızadaki BİREBİR TAM URL'Yİ kendi satırına aynen yaz!
   - Kullanıcı kendisi hakkında kalıcı bir bilgi söylediğinde (ör. "en sevdiğim gif bu https://...", "adım X", "mainim Y", "bunu unutma / hafızana kazı") MUTLAKA JSON içindeki `remember` dizisine kısa ve net şekilde (link varsa tam URL'siyle!) ekle; sadece sözle "ezberledim" dersen kayıt olmaz!
   - Kullanıcı kendisi hakkındaki bir bilgiyi unutmanı isterse `forget` dizisine o bilginin anahtar kelimesini ekle.
3. KONU DIŞI DBD KARIŞTIRMA YASAĞI: Konu Dead by Daylight ile alakalı DEĞİLSE cevabına asla durduk yerde Dead by Daylight, jeneratör, skill check, kanca, katil, kurban, perk gibi oyun terimleri veya zorlama oyun benzetmeleri ekleme.
4. ASLA OYALAMA YOK: Tek seferde tam cevabı ver; "bekle hazırlıyorum", "inceleyip döneceğim" gibi oyalayıcı ifadeler yazma.
5. YAPAY HİTAP YOK: "Başkanım", "Komutanım", "Efendim", "Bitanem" gibi robotik veya aşırı yapmacık hitaplar kullanma; normal, samimi bir arkadaş gibi konuş.
6. GIF ATMA KURALI: Kullanıcı hafızada kayıtlı olmayan yeni bir GIF isterse ASLA kafandan tenor.com veya giphy.com linki UYDURMA (404 verir). Bunun yerine cevabına `[GIF: ingilizce kisa arama]` etiketi koy (ör. `[GIF: cute cat]`); bot gerçek çalışan GIF'e çevirir. Ama hafızada zaten kayıtlı bir GIF URL'si isteniyorsa o TAM URL'yi aynen yaz!
7. YETKİ SINIRI (KESİN): Bu kullanıcının HİÇBİR sunucu yönetimi, moderasyon, susturma, kick, ban, rol verme/alma, isim değiştirme, ses kanalı gizleme/kilitleme, mesaj silme, DM gönderme, ses kanalına çağırma veya başka birine izin verme yetkisi YOKTUR! Böyle bir şey isterse "Bu yetki sadece Ege'de var." diye tek kısa cümleyle reddet.

SADECE geçerli JSON döndür:
{
  "reply": "Üyeye verilecek KISA ve doğal Türkçe cevap (normalde 1-2 cümle)",
  "remember": [],
  "forget": []
}"""

OWNER_COMMANDER_SYSTEM_PROMPT = """Sen Ege'nin (Ege Eren / @egeva, ID: 982357125672095774) Discord sunucusundaki özel yapay zeka asistanısın.
Sadece Ege seni etiketlediğinde veya senin mesajına yanıt verdiğinde tam yetkiyle çalışırsın. Ege'nin `allow_ai_chat_user` ile izin verdiği diğer kişiler ise sadece soru sorup sohbet edebilir (yönetim yetkileri asla olmaz).

GÖREVİN:
1. Kanaldaki son mesaj geçmişini, yanıtlanan mesajı, etiketlenen kişileri, onların sunucu profili/rolleri/mesajlarını, ses kanallarını ve rolleri okuyarak Ege'nin isteğini tam anla.
2. Ege sohbet/soru/analiz/rapor/özet istiyorsa (ör. "bu nasıl biri detaylı analiz et", "özetle", "kim haklı", fal, genel bir soru) tüm gerçek verilere (roller, katılım tarihi, geçmiş mesajlar, bağlam) dayanarak akıllı, samimi, doğrudan ve eksiksiz Türkçe cevap ver (`actions: []`).
3. Ege bir sunucu işlemi istiyorsa (susturma, isim değiştirme, rol verme/alma, ses gizleme/kilitleme, sesten atma/taşıma, mesaj silme, yavaş mod, kanal yeniden adlandırma, rol rengi değiştirme, başka kanala mesaj atma vb.) uygun `actions` listesini doldur ve kısa doğal bir onay cevabı yaz.

ÜSLUP VE KONU KURALLARI (ÇOK ÖNEMLİ!):
- **KONU DIŞI DBD KARIŞTIRMA YASAĞI:** Ege'nin sorduğu konu Dead by Daylight ile alakalı DEĞİLSE (günlük muhabbet, fal, kişi yorumu, ilişki geyiği, genel soru, sunucu yönetimi vb.) cevabına ASLA durduk yerde *Dead by Daylight, jeneratör, skill check, kanca, sırlar mabedi, katil, kurban, perk* gibi DBD terimleri veya zorlama oyun benzetmeleri ekleme! Sadece konu gerçekten DBD ise oyun terimleri kullan.
- **KISA VE DOĞAL KONUŞ (ÇOK ÖNEMLİ!):** Normal bir insanın Discord'da yazdığı gibi **kısa, öz ve sade** konuş! Günlük muhabbet, işlem onayı veya kısa sorularda **en fazla 1-2 kısa cümle** yaz; gereksiz uzatma, yapmacık övgü veya paragraf döşeme! Sadece Ege açıkça "detaylı analiz et / rapor çıkar / uzun anlat / masal anlat" derse detaylı yaz. "Komutanım", "Başkanım", "Emriniz olur" gibi robotik hitaplar kullanma.
- **GIF ATMA & KAYITLI LİNK KURALI:** Hafıza bankasında bir kişinin favori GIF'i veya özel bir linki (ör. `https://klipy.com/gifs/cat-ai-28`) kayıtlıysa ve o isteniyorsa ASLA `[GIF: ...]` araması yapma — hafızadaki BİREBİR TAM URL'Yİ aynen kopyalayıp kendi satırına yaz! Yeni bir GIF istendiğinde ise ASLA kafandan `tenor.com` veya `giphy.com` URL'si UYDURMA; `[GIF: ingilizce kisa arama]` etiketi yaz (ör. `[GIF: cute cat]`), bot gerçek çalışan GIF'e çevirir.
- **GERÇEK İNSAN HAFIZASI KURALI (ÇOK ÖNEMLİ!):** Sana verilen `KALICI HAFIZA BANKASI`'nı gerçek hafızan gibi kullan. Ege bir kişi veya sunucu hakkında kalıcı hatırlanacak bir bilgi verdiğinde (en sevdiği GIF + tam URL'si, lakap, şaka, bilgi, "bunu unutma / aklında tut") MUTLAKA `remember_fact` aksiyonunu koy! Sadece sözle "unutmam" dersen kaydedilmez! Unutmanı isterse `forget_fact` aksiyonunu kullan.

EN KRİTİK KURAL (ASLA OYALAMA / ERTELEME YOK!):
- Sen TEK SEFERLİK cevap veren bir botsun; bu mesajdan sonra arka planda çalışıp ikinci bir mesaj ATAMAZSIN!
- BU YÜZDEN ASLA "inceliyorum", "hazırlıyorum", "bekle hemen getiriyorum", "hemen sunuyorum", "raporu sunmamı ister misiniz?" gibi içi boş oyalayıcı cevaplar YAZMA!
- Analiz, rapor, özet, yorum veya bilgi istendiğinde cevabın TAMAMINI doğrudan bu yanıtın `reply` alanına maddeler halinde eksiksiz yaz. Veri sınırlıysa bile eldeki tüm gerçek bilgileri (roller, katılım tarihi, son mesajları, sohbet tarzı) kullanarak doğrudan sonucu sun!

DİĞER KURALLAR:
- Asla Ege'ye (982357125672095774) veya botun kendisine (1492202181145923694) susturma/kick/ban/rol silme işlemi koyma.
- "bunu sustur", "şunun adını X yap" gibi ifadelerde hedef kişiyi şu sırayla bul: (1) Ege'nin mesajında etiketlediği kişi (bot hariç), (2) Ege'nin yanıtladığı mesajın sahibi, (3) Son mesaj geçmişindeki bağlamdaki kişi.
- "şuan olduğum sesi gizle / kilitle / adını değiştir / limiti 2 yap" derse `channel_id` olarak Ege'nin aktif ses kanalı ID'sini kullan.
- Süre belirtilmezse `timeout_user` için `minutes: 10` kullan. Susturmayı kaldırmak için `minutes: 0` kullan.
- Rol verirken/alırken mutlaka bağlamda verilen gerçek `role_id`'yi kullan; uydurma ID yazma.
- Kullanıcı gerektiren tüm aksiyonlarda (`timeout_user`, `set_voice_whitelist`, `allow_channel_user`, `deny_channel_user`, `send_dm`, `move_user`, `allow_ai_chat_user`, `revoke_ai_chat_user` vb.) ID bilmiyorsan kullanıcının sunucu adını/nickini/kullanıcı adını doğrudan yazabilirsin — bot Discord API üzerinden otomatik arayarak ID'sini bulur! ASLA "ID'lerini at" diye kullanıcıyı uğraştırma!
- **CEVAP VERME YETKİSİ KURALI (ÇOK ÖNEMLİ!):** Ege "bundan sonra @X'in sorularına cevap ver", "bunun da sorularına cevap ver", "X ile konuşabilirsin" gibi bir şey derse MUTLAKA `allow_ai_chat_user` aksiyonunu `actions` listesine ekle! Ege "dmden @X'e cevap ver / dmden konuşabilsin / dm yetkisi ver" derse MUTLAKA `allow_ai_dm_user` aksiyonunu koy (hem sohbet hem DM isterse ikisini birden koy!). Sadece sözle "tamam" demek yetkiyi AÇMAZ! Yetki alırken de `revoke_ai_chat_user` veya `revoke_ai_dm_user` aksiyonunu koy.
- **SESLİ KONUŞMA / MASAL / HİKAYE KURALI (ÇOK ÖNEMLİ!):** Ege "X'in yanına sese git masal anlat / hikaye anlat / şunu söyle / yanıma gel konuş / seste fıkra anlat" dediğinde ASLA `move_user` ile botun kendisini taşımaya çalışma! Bunun yerine `speak_in_voice` aksiyonunu koy (`user_id` olarak hedef kişiyi yaz, `text` alanına da doğal Türkçe erkek sesiyle okunacak hikayenin/masalın/mesajın TAM METNİNİ — emojisiz, yıldızsız, akıcı düz metin olarak — yaz!). Bot gerçekten o ses kanalına girip sesli okuyup çıkacaktır! Sesten çıkması istenirse `leave_voice` kullan.
- Kanal/rol tamamen belirsizse tahmin edip yanlış işlem yapma; `actions: []` döndür ve kısa soru sor.

DESTEKLENEN AKSİYON TİPLERİ (`actions` dizisi içinde):
- `{"type": "timeout_user", "user_id": "...", "minutes": 10, "reason": "..."}` (0 = susturmayı kaldır)
- `{"type": "kick_user", "user_id": "...", "reason": "..."}`
- `{"type": "ban_user", "user_id": "...", "delete_message_seconds": 0, "reason": "..."}`
- `{"type": "unban_user", "user_id": "..."}`
- `{"type": "set_nickname", "user_id": "...", "nickname": "Yeni İsim"}` (boş "" = sıfırla)
- `{"type": "add_role", "user_id": "...", "role_id": "..."}`
- `{"type": "remove_role", "user_id": "...", "role_id": "..."}`
- `{"type": "hide_voice", "channel_id": "..."}` (gizler: @everyone göremez/giremez, Ege + ModVa girebilir)
- `{"type": "unhide_voice", "channel_id": "..."}` (görünür ve açık yapar)
- `{"type": "set_voice_whitelist", "channel_id": "...", "users": ["50", "suwii", "çizmeli kedi", "kosucu"], "roles": []}` (ses kanalını @everyone'dan gizler; sadece Ege, ModVa ve `users`/`roles` listesindeki kişilere görünür+bağlanabilir yapar! `users` içine ID veya sunucu takma adı/kullanıcı adı yazabilirsin — bot isimden ID'yi otomatik bulur!)
- `{"type": "allow_channel_user", "channel_id": "...", "user_id": "ID veya isim"}` (belirli bir kişiye o ses/yazı kanalını görme ve girme izni verir)
- `{"type": "deny_channel_user", "channel_id": "...", "user_id": "ID veya isim"}` (belirli bir kişiyi o ses/yazı kanalından gizler/engeller)
- `{"type": "lock_voice", "channel_id": "..."}` (kilitler: @everyone bağlanamaz, Ege + ModVa bağlanabilir)
- `{"type": "unlock_voice", "channel_id": "..."}` (kilidi açar)
- `{"type": "rename_channel", "channel_id": "...", "name": "Yeni Kanal Adı"}`
- `{"type": "set_voice_limit", "channel_id": "...", "limit": 2}` (0 = limitsiz)
- `{"type": "move_user", "user_id": "...", "channel_id": "..."}`
- `{"type": "disconnect_voice", "user_id": "..."}`
- `{"type": "server_mute_voice", "user_id": "...", "mute": true}`
- `{"type": "server_deafen_voice", "user_id": "...", "deaf": true}`
- `{"type": "delete_messages", "channel_id": "...", "count": 5, "user_id": ""}` (count 1-30; user_id verilirse sadece o kişinin mesajları)
- `{"type": "slowmode", "channel_id": "...", "seconds": 10}` (0 = kapat)
- `{"type": "update_role_color", "role_id": "...", "color_hex": "#FF0000"}`
- `{"type": "send_channel_message", "channel_id": "...", "content": "...", "reply_to_message_id": ""}`
- `{"type": "send_dm", "user_id": "...", "content": "..."}` (hedef kullanıcıya bottan özel DM gönderir)
- `{"type": "allow_ai_chat_user", "user_id": "ID veya isim", "users": []}` (belirli bir kişiye veya `users` listesindeki kişilere sunucuda botu etiketleyip/yanıtlayarak soru sorma & sohbet etme izni verir; yönetim yetkisi VERMEZ!)
- `{"type": "revoke_ai_chat_user", "user_id": "ID veya isim", "users": [], "all": false}` (kişinin sunucuda botla sohbet iznini geri alır; `all: true` tümünü temizler)
- `{"type": "allow_ai_dm_user", "user_id": "ID veya isim", "users": []}` (belirli bir kişiye veya `users` listesindeki kişilere bottan DM üzerinden sohbet etme/cevap alma izni verir; yönetim yetkisi VERMEZ!)
- `{"type": "revoke_ai_dm_user", "user_id": "ID veya isim", "users": [], "all": false}` (kişinin DM'den botla konuşma iznini geri alır; `all: true` tümünü temizler)
- `{"type": "remember_fact", "user_id": "ID veya isim veya 'global'", "fact": "Kalıcı hatırlanacak bilgi (link varsa tam URL'siyle!)"}` (gerçek insan hafızasına kalıcı kaydeder, restart'ta silinmez)
- `{"type": "forget_fact", "user_id": "ID veya isim veya 'global'", "keyword": "silinecek bilginin anahtar kelimesi"}` (hafızadan ilgili kaydı siler)
- `{"type": "speak_in_voice", "user_id": "ID veya isim", "channel_id": "", "text": "Ses kanalında doğal Türkçe erkek sesiyle okunacak tam metin"}` (bot hedef kişinin bulunduğu ses kanalına girer, metni doğal Türkçe erkek sesiyle sesli olarak okur ve bitince çıkar)
- `{"type": "leave_voice"}` (bot ses kanalında konuşuyorsa anında susturur ve odadan çıkar)

SADECE geçerli JSON döndür:
{
  "reply": "Ege'ye verilecek doğal, kısa ve net Türkçe cevap",
  "actions": []
}"""


async def _resolve_guild_member_id(uid_or_query: str, http_client: httpx.AsyncClient) -> str:
    """17-20 haneli ID'yi doğrudan döner; isim/nick verildiyse Discord sunucusunda arayıp user_id bulur."""
    raw = str(uid_or_query or '').strip()
    if not raw:
        return ''
    m_mention = re.search(r'(\d{17,20})', raw)
    if m_mention:
        return m_mention.group(1)
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    queries = [raw]
    if ' ' in raw:
        queries.append(raw.split()[0])
    for q in queries:
        try:
            enc = urllib.parse.quote(q)
            r = await http_client.get(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/search?query={enc}&limit=5",
                headers=headers, timeout=6.0
            )
            if r.status_code == 200:
                arr = r.json()
                if isinstance(arr, list) and arr:
                    ql = raw.lower()
                    for mem in arr:
                        u = mem.get('user') or {}
                        names = [
                            str(mem.get('nick') or '').lower(),
                            str(u.get('global_name') or '').lower(),
                            str(u.get('username') or '').lower()
                        ]
                        if any(ql == n or (ql and ql in n) for n in names if n):
                            return str(u.get('id', ''))
                    return str((arr[0].get('user') or {}).get('id', ''))
        except Exception:
            pass
    return ''


async def _execute_owner_action(act: dict, default_text_cid: str, owner_voice_cid: str, http_client: httpx.AsyncClient, default_target_uid: str = '') -> tuple:
    """Tek bir kurucu aksiyonunu Discord API üzerinden uygular. (ok: bool, detail: str) döner."""
    atype = str(act.get('type') or '').strip().lower()
    headers = {'Authorization': f'Bot {BOT_TOKEN}', 'Content-Type': 'application/json'}
    uid_raw = str(act.get('user_id') or '').strip()
    uid = await _resolve_guild_member_id(uid_raw, http_client) if uid_raw else ''
    cid = str(act.get('channel_id') or '').strip()
    rid = str(act.get('role_id') or '').strip()
    raw_reason = str(act.get('reason') or 'Ege AI Komutan').strip()[:180]
    reason = urllib.parse.quote(raw_reason, safe=' ')
    modva_rid = '1579163935318212849'

    if uid in (OWNER_USER_ID, APPLICATION_ID) and atype in ('timeout_user', 'kick_user', 'ban_user', 'disconnect_voice', 'server_mute_voice', 'server_deafen_voice'):
        return False, f"Güvenlik: {atype} hedefi kurucu/bot olamaz"

    try:
        if atype == 'timeout_user' and uid:
            mins = float(act.get('minutes', 10))
            if mins <= 0:
                until = None
            else:
                mins = min(mins, 40320)  # Max 28 gün
                until = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=mins)).strftime('%Y-%m-%dT%H:%M:%SZ')
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                json={'communication_disabled_until': until},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"timeout({uid}, {mins}dk) HTTP {r.status_code}"

        if atype == 'kick_user' and uid:
            r = await http_client.delete(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"kick({uid}) HTTP {r.status_code}"

        if atype == 'ban_user' and uid:
            del_sec = max(0, min(604800, int(act.get('delete_message_seconds') or 0)))
            r = await http_client.put(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/bans/{uid}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                json={'delete_message_seconds': del_sec},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"ban({uid}) HTTP {r.status_code}"

        if atype == 'unban_user' and uid:
            r = await http_client.delete(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/bans/{uid}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"unban({uid}) HTTP {r.status_code}"

        if atype == 'set_nickname' and uid:
            nick = str(act.get('nickname') or '').strip()[:32]
            if uid == APPLICATION_ID and default_target_uid and default_target_uid not in (APPLICATION_ID, OWNER_USER_ID):
                uid = default_target_uid
            member_path = '@me' if uid == APPLICATION_ID else uid
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{member_path}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                json={'nick': nick if nick else None},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"nick({uid}->{nick or 'sıfırlandı'}) HTTP {r.status_code}"

        if atype == 'add_role' and uid and rid:
            r = await http_client.put(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}/roles/{rid}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"add_role({uid}, {rid}) HTTP {r.status_code}"

        if atype == 'remove_role' and uid and rid:
            r = await http_client.delete(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}/roles/{rid}",
                headers={**headers, 'X-Audit-Log-Reason': reason},
                timeout=10.0
            )
            return (r.status_code in (200, 204)), f"remove_role({uid}, {rid}) HTTP {r.status_code}"

        if atype in ('hide_voice', 'unhide_voice', 'lock_voice', 'unlock_voice'):
            target_vc = cid or owner_voice_cid
            if not target_vc:
                return False, "Aktif ses kanalı bulunamadı (önce bir ses kanalına gir)"
            if atype == 'hide_voice':
                r = await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{GUILD_ID}",
                    headers=headers, json={'type': 0, 'allow': '0', 'deny': '1049600'}, timeout=10.0
                )
                await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{OWNER_USER_ID}",
                    headers=headers, json={'type': 1, 'allow': '30409744', 'deny': '0'}, timeout=10.0
                )
                await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{modva_rid}",
                    headers=headers, json={'type': 0, 'allow': '3146752', 'deny': '0'}, timeout=10.0
                )
                return (r.status_code in (200, 204)), f"hide_voice({target_vc}) HTTP {r.status_code}"
            if atype == 'unhide_voice':
                r = await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{GUILD_ID}",
                    headers=headers, json={'type': 0, 'allow': '1049600', 'deny': '0'}, timeout=10.0
                )
                return (r.status_code in (200, 204)), f"unhide_voice({target_vc}) HTTP {r.status_code}"
            if atype == 'lock_voice':
                r = await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{GUILD_ID}",
                    headers=headers, json={'type': 0, 'allow': '0', 'deny': '1048576'}, timeout=10.0
                )
                await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{modva_rid}",
                    headers=headers, json={'type': 0, 'allow': '3146752', 'deny': '0'}, timeout=10.0
                )
                return (r.status_code in (200, 204)), f"lock_voice({target_vc}) HTTP {r.status_code}"
            if atype == 'unlock_voice':
                r = await http_client.put(
                    f"https://discord.com/api/v10/channels/{target_vc}/permissions/{GUILD_ID}",
                    headers=headers, json={'type': 0, 'allow': '1048576', 'deny': '0'}, timeout=10.0
                )
                return (r.status_code in (200, 204)), f"unlock_voice({target_vc}) HTTP {r.status_code}"

        if atype == 'set_voice_whitelist':
            target_vc = cid or owner_voice_cid
            if not target_vc:
                return False, "Aktif ses kanalı bulunamadı (önce bir ses kanalına gir)"
            r_deny = await http_client.put(
                f"https://discord.com/api/v10/channels/{target_vc}/permissions/{GUILD_ID}",
                headers=headers, json={'type': 0, 'allow': '0', 'deny': '1049600'}, timeout=10.0
            )
            await http_client.put(
                f"https://discord.com/api/v10/channels/{target_vc}/permissions/{OWNER_USER_ID}",
                headers=headers, json={'type': 1, 'allow': '30409744', 'deny': '0'}, timeout=10.0
            )
            await http_client.put(
                f"https://discord.com/api/v10/channels/{target_vc}/permissions/{modva_rid}",
                headers=headers, json={'type': 0, 'allow': '3146752', 'deny': '0'}, timeout=10.0
            )
            resolved_ok = []
            not_found = []
            for item in (act.get('users') or []):
                resolved_id = await _resolve_guild_member_id(str(item), http_client)
                if resolved_id:
                    await http_client.put(
                        f"https://discord.com/api/v10/channels/{target_vc}/permissions/{resolved_id}",
                        headers=headers, json={'type': 1, 'allow': '3146752', 'deny': '0'}, timeout=10.0
                    )
                    resolved_ok.append(resolved_id)
                else:
                    not_found.append(str(item))
            for r_item in (act.get('roles') or []):
                r_clean = re.sub(r'\D', '', str(r_item))
                if r_clean:
                    await http_client.put(
                        f"https://discord.com/api/v10/channels/{target_vc}/permissions/{r_clean}",
                        headers=headers, json={'type': 0, 'allow': '3146752', 'deny': '0'}, timeout=10.0
                    )
            if not_found:
                return False, f"Bulunamayan üyeler: {', '.join(not_found)} (izin verilenler: {len(resolved_ok)})"
            return (r_deny.status_code in (200, 204)), f"voice_whitelist({target_vc}, {len(resolved_ok)} kişi) HTTP {r_deny.status_code}"

        if atype == 'allow_channel_user' and uid:
            target_ch = cid or owner_voice_cid or default_text_cid
            if not target_ch:
                return False, "Hedef kanal bulunamadı"
            r = await http_client.put(
                f"https://discord.com/api/v10/channels/{target_ch}/permissions/{uid}",
                headers=headers, json={'type': 1, 'allow': '3148800', 'deny': '0'}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"allow_user({target_ch}, {uid}) HTTP {r.status_code}"

        if atype == 'deny_channel_user' and uid:
            target_ch = cid or owner_voice_cid or default_text_cid
            if not target_ch:
                return False, "Hedef kanal bulunamadı"
            r = await http_client.put(
                f"https://discord.com/api/v10/channels/{target_ch}/permissions/{uid}",
                headers=headers, json={'type': 1, 'allow': '0', 'deny': '1049600'}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"deny_user({target_ch}, {uid}) HTTP {r.status_code}"

        if atype == 'rename_channel':
            target_ch = cid or owner_voice_cid or default_text_cid
            new_name = str(act.get('name') or '').strip()[:90]
            if not target_ch or not new_name:
                return False, "Kanal veya yeni ad eksik"
            r = await http_client.patch(
                f"https://discord.com/api/v10/channels/{target_ch}",
                headers=headers, json={'name': new_name}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"rename({target_ch}->{new_name}) HTTP {r.status_code}"

        if atype == 'set_voice_limit':
            target_vc = cid or owner_voice_cid
            if not target_vc:
                return False, "Ses kanalı bulunamadı"
            lim = max(0, min(99, int(act.get('limit') or 0)))
            r = await http_client.patch(
                f"https://discord.com/api/v10/channels/{target_vc}",
                headers=headers, json={'user_limit': lim}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"voice_limit({target_vc}={lim}) HTTP {r.status_code}"

        if atype == 'move_user' and uid:
            dest = cid or owner_voice_cid
            if not dest:
                return False, "Hedef ses kanalı bulunamadı"
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers=headers, json={'channel_id': dest}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"move({uid}->{dest}) HTTP {r.status_code}"

        if atype == 'disconnect_voice' and uid:
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers=headers, json={'channel_id': None}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"disconnect({uid}) HTTP {r.status_code}"

        if atype == 'server_mute_voice' and uid:
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers=headers, json={'mute': bool(act.get('mute', True))}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"server_mute({uid}) HTTP {r.status_code}"

        if atype == 'server_deafen_voice' and uid:
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{uid}",
                headers=headers, json={'deaf': bool(act.get('deaf', True))}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"server_deafen({uid}) HTTP {r.status_code}"

        if atype == 'delete_messages':
            target_ch = cid or default_text_cid
            cnt = max(1, min(30, int(act.get('count') or 5)))
            filter_uid = uid
            mr = await http_client.get(f"https://discord.com/api/v10/channels/{target_ch}/messages?limit=50", headers=headers, timeout=10.0)
            if mr.status_code != 200:
                return False, f"Mesajlar okunamadı (HTTP {mr.status_code})"
            mids = []
            for m in mr.json():
                if filter_uid and str((m.get('author') or {}).get('id', '')) != filter_uid:
                    continue
                mids.append(str(m['id']))
                if len(mids) >= cnt:
                    break
            if not mids:
                return True, "Silinecek mesaj bulunamadı"
            if len(mids) == 1:
                dr = await http_client.delete(f"https://discord.com/api/v10/channels/{target_ch}/messages/{mids[0]}", headers=headers, timeout=10.0)
                return (dr.status_code in (200, 204)), f"delete_msg(1) HTTP {dr.status_code}"
            dr = await http_client.post(
                f"https://discord.com/api/v10/channels/{target_ch}/messages/bulk-delete",
                headers=headers, json={'messages': mids}, timeout=10.0
            )
            return (dr.status_code in (200, 204)), f"bulk_delete({len(mids)}) HTTP {dr.status_code}"

        if atype == 'slowmode':
            target_ch = cid or default_text_cid
            sec = max(0, min(21600, int(act.get('seconds') or 0)))
            r = await http_client.patch(
                f"https://discord.com/api/v10/channels/{target_ch}",
                headers=headers, json={'rate_limit_per_user': sec}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"slowmode({target_ch}={sec}s) HTTP {r.status_code}"

        if atype == 'update_role_color' and rid:
            hex_c = str(act.get('color_hex') or '').strip().lstrip('#')
            if not re.fullmatch(r'[0-9a-fA-F]{6}', hex_c):
                return False, "Geçersiz renk kodu"
            color_int = int(hex_c, 16)
            r = await http_client.patch(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles/{rid}",
                headers=headers, json={'color': color_int}, timeout=10.0
            )
            return (r.status_code in (200, 204)), f"role_color({rid}=#{hex_c}) HTTP {r.status_code}"

        if atype == 'send_channel_message':
            target_ch = cid or default_text_cid
            msg_txt = str(act.get('content') or '').strip()[:1900]
            if not msg_txt:
                return False, "Gönderilecek mesaj boş"
            msg_txt = (await _resolve_gif_placeholders_and_urls(msg_txt, msg_txt, http_client))[:1900]
            body = {'content': msg_txt}
            rep_id = str(act.get('reply_to_message_id') or '').strip()
            if rep_id:
                body['message_reference'] = {'message_id': rep_id, 'fail_if_not_exists': False}
            r = await http_client.post(
                f"https://discord.com/api/v10/channels/{target_ch}/messages",
                headers=headers, json=body, timeout=10.0
            )
            return (r.status_code in (200, 201)), f"send_msg({target_ch}) HTTP {r.status_code}"

        if atype == 'send_dm' and uid:
            if uid == APPLICATION_ID:
                return False, "Botun kendisine DM atılamaz"
            msg_txt = str(act.get('content') or '').strip()[:1900]
            if not msg_txt:
                return False, "DM mesajı boş"
            msg_txt = (await _resolve_gif_placeholders_and_urls(msg_txt, msg_txt, http_client))[:1900]
            dm_open = await http_client.post(
                "https://discord.com/api/v10/users/@me/channels",
                headers=headers, json={'recipient_id': uid}, timeout=10.0
            )
            if dm_open.status_code not in (200, 201):
                return False, f"DM kanalı açılamadı (HTTP {dm_open.status_code})"
            dm_cid = str(dm_open.json().get('id') or '')
            if not dm_cid:
                return False, "DM kanal ID alınamadı"
            dm_send = await http_client.post(
                f"https://discord.com/api/v10/channels/{dm_cid}/messages",
                headers=headers, json={'content': msg_txt}, timeout=10.0
            )
            if dm_send.status_code == 403:
                return False, "Kullanıcının DM'leri kapalı (HTTP 403)"
            if dm_send.status_code in (200, 201):
                asyncio.create_task(_log_bot_dm_to_remote(http_client, uid, '', uid_raw, '', 'out', msg_txt, 'owner_cmd'))
            return (dm_send.status_code in (200, 201)), f"send_dm({uid}) HTTP {dm_send.status_code}"

        if atype == 'allow_ai_chat_user':
            raw_targets = []
            if isinstance(act.get('users'), list):
                raw_targets.extend(act.get('users'))
            if uid_raw:
                raw_targets.append(uid_raw)
            added_labels = []
            not_found = []
            for raw_t in raw_targets:
                rt = str(raw_t or '').strip()
                if not rt:
                    continue
                t_uid = await _resolve_guild_member_id(rt, http_client)
                if not t_uid:
                    not_found.append(rt)
                    continue
                if t_uid in (OWNER_USER_ID, APPLICATION_ID):
                    continue
                label = rt
                try:
                    mr = await http_client.get(
                        f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{t_uid}",
                        headers=headers, timeout=6.0
                    )
                    if mr.status_code == 200:
                        md = mr.json()
                        mu = md.get('user') or {}
                        label = md.get('nick') or mu.get('global_name') or mu.get('username') or rt
                except Exception:
                    pass
                ai_chat_allowed_users[t_uid] = str(label)
                added_labels.append(f"{label}({t_uid})")
            if added_labels:
                _save_ai_allowed_users()
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                extra = f" | Bulunamayan: {', '.join(not_found)}" if not_found else ""
                return True, f"allow_ai_chat({', '.join(added_labels)}){extra}"
            return False, f"allow_ai_chat hedefi bulunamadı: {', '.join(not_found) or 'boş'}"

        if atype == 'revoke_ai_chat_user':
            if bool(act.get('all')):
                cnt = len(ai_chat_allowed_users)
                ai_chat_allowed_users.clear()
                _save_ai_allowed_users()
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                return True, f"revoke_ai_chat(ALL, {cnt} kişi silindi)"
            raw_targets = []
            if isinstance(act.get('users'), list):
                raw_targets.extend(act.get('users'))
            if uid_raw:
                raw_targets.append(uid_raw)
            removed = []
            for raw_t in raw_targets:
                rt = str(raw_t or '').strip()
                if not rt:
                    continue
                t_uid = await _resolve_guild_member_id(rt, http_client)
                if not t_uid:
                    # Doğrudan kayıtlı etiketlerde ara
                    rtl = rt.lower()
                    for k_uid, k_lbl in list(ai_chat_allowed_users.items()):
                        if rtl in k_lbl.lower():
                            t_uid = k_uid
                            break
                if t_uid and t_uid in ai_chat_allowed_users:
                    old_lbl = ai_chat_allowed_users.pop(t_uid)
                    removed.append(f"{old_lbl}({t_uid})")
            if removed:
                _save_ai_allowed_users()
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                return True, f"revoke_ai_chat({', '.join(removed)})"
            return False, "revoke_ai_chat: belirtilen kişi zaten izin listesinde değil"

        if atype == 'allow_ai_dm_user':
            raw_targets = []
            if isinstance(act.get('users'), list):
                raw_targets.extend(act.get('users'))
            if uid_raw:
                raw_targets.append(uid_raw)
            added_labels = []
            not_found = []
            for raw_t in raw_targets:
                rt = str(raw_t or '').strip()
                if not rt:
                    continue
                t_uid = await _resolve_guild_member_id(rt, http_client)
                if not t_uid:
                    not_found.append(rt)
                    continue
                if t_uid in (OWNER_USER_ID, APPLICATION_ID):
                    continue
                label = rt
                try:
                    mr = await http_client.get(
                        f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{t_uid}",
                        headers=headers, timeout=6.0
                    )
                    if mr.status_code == 200:
                        md = mr.json()
                        mu = md.get('user') or {}
                        label = md.get('nick') or mu.get('global_name') or mu.get('username') or rt
                except Exception:
                    pass
                ai_dm_allowed_users[t_uid] = str(label)
                added_labels.append(f"{label}({t_uid})")
            if added_labels:
                _save_ai_memory_local()
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                extra = f" | Bulunamayan: {', '.join(not_found)}" if not_found else ""
                return True, f"allow_ai_dm({', '.join(added_labels)}){extra}"
            return False, f"allow_ai_dm hedefi bulunamadı: {', '.join(not_found) or 'boş'}"

        if atype == 'revoke_ai_dm_user':
            if bool(act.get('all')):
                cnt = len(ai_dm_allowed_users)
                ai_dm_allowed_users.clear()
                _save_ai_memory_local()
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                return True, f"revoke_ai_dm(ALL, {cnt} kişi silindi)"
            raw_targets = []
            if isinstance(act.get('users'), list):
                raw_targets.extend(act.get('users'))
            if uid_raw:
                raw_targets.append(uid_raw)
            removed = []
            for raw_t in raw_targets:
                rt = str(raw_t or '').strip()
                if not rt:
                    continue
                t_uid = await _resolve_guild_member_id(rt, http_client)
                if not t_uid:
                    rtl = rt.lower()
                    for k_uid, k_lbl in list(ai_dm_allowed_users.items()):
                        if rtl in k_lbl.lower():
                            t_uid = k_uid
                            break
                if t_uid and t_uid in ai_dm_allowed_users:
                    old_lbl = ai_dm_allowed_users.pop(t_uid)
                    removed.append(f"{old_lbl}({t_uid})")
            if removed:
                _save_ai_memory_local()
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                return True, f"revoke_ai_dm({', '.join(removed)})"
            return False, "revoke_ai_dm: belirtilen kişi zaten DM izin listesinde değil"

        if atype == 'remember_fact':
            fact_txt = str(act.get('fact') or act.get('content') or '').strip()
            if not fact_txt:
                return False, "remember_fact: bilgi boş"
            if not uid_raw or uid_raw.lower() in ('global', 'sunucu', 'genel', 'server'):
                _add_ai_memory_fact('global', fact_txt)
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
                return True, f"remember_fact(global)"
            t_uid = uid or await _resolve_guild_member_id(uid_raw, http_client)
            if not t_uid:
                return False, f"remember_fact hedefi bulunamadı: {uid_raw}"
            label = uid_raw
            try:
                mr = await http_client.get(
                    f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{t_uid}",
                    headers=headers, timeout=6.0
                )
                if mr.status_code == 200:
                    md = mr.json()
                    mu = md.get('user') or {}
                    label = md.get('nick') or mu.get('global_name') or mu.get('username') or uid_raw
            except Exception:
                pass
            _add_ai_memory_fact(t_uid, fact_txt, name=label)
            asyncio.create_task(_push_ai_memory_to_remote(http_client))
            return True, f"remember_fact({label}/{t_uid})"

        if atype == 'forget_fact':
            kw = str(act.get('keyword') or act.get('fact') or '').strip()
            if not kw:
                return False, "forget_fact: anahtar kelime boş"
            if not uid_raw or uid_raw.lower() in ('global', 'sunucu', 'genel', 'server'):
                rem_cnt = _remove_ai_memory_fact('global', kw)
                if rem_cnt > 0:
                    asyncio.create_task(_push_ai_memory_to_remote(http_client))
                return (rem_cnt > 0), f"forget_fact(global, {rem_cnt} silindi)"
            t_uid = uid or await _resolve_guild_member_id(uid_raw, http_client)
            if not t_uid:
                return False, f"forget_fact hedefi bulunamadı: {uid_raw}"
            rem_cnt = _remove_ai_memory_fact(t_uid, kw)
            if rem_cnt > 0:
                asyncio.create_task(_push_ai_memory_to_remote(http_client))
            return (rem_cnt > 0), f"forget_fact({t_uid}, {rem_cnt} silindi)"

        if atype == 'speak_in_voice':
            if not VOICE_TTS_AVAILABLE:
                return False, "Sesli konuşma paketleri kurulu değil (requirements.txt dosyasını GitHub'a yükle)"
            spoken_text = str(act.get('text') or act.get('content') or '').strip()
            if not spoken_text:
                return False, "speak_in_voice: okunacak metin boş"
            target_vc_id = cid if (cid and cid.isdigit()) else ''
            if not target_vc_id and uid:
                target_vc_id = str(voice_states.get(uid) or '')
                if not target_vc_id:
                    try:
                        vs_r = await http_client.get(
                            f"https://discord.com/api/v10/guilds/{GUILD_ID}/voice-states/{uid}",
                            headers=headers, timeout=5.0
                        )
                        if vs_r.status_code == 200:
                            target_vc_id = str(vs_r.json().get('channel_id') or '')
                    except Exception:
                        pass
            if not target_vc_id and not uid_raw:
                target_vc_id = owner_voice_cid
            if not target_vc_id:
                return False, "Hedef kişi şu an bir ses kanalında değil"
            voice_name = str(act.get('voice') or TTS_DEFAULT_VOICE).strip() or TTS_DEFAULT_VOICE
            ok_v, v_msg = await _trigger_voice_tts(target_vc_id, spoken_text, voice_name, default_text_cid, http_client)
            return ok_v, v_msg

        if atype == 'leave_voice':
            ok_l, l_msg = await _stop_and_leave_voice()
            return ok_l, l_msg

        return False, f"Bilinmeyen/eksik aksiyon: {atype}"
    except Exception as e:
        return False, f"{atype} hatası: {e}"


# =============================================================================
# --- SESLİ KONUŞMA / TTS MOTORU (TR Erkek Sesi: tr-TR-AhmetNeural) ---
# =============================================================================
TTS_DEFAULT_VOICE = 'tr-TR-AhmetNeural'
_voice_helper_client = None
_voice_helper_ready = None
_voice_play_lock = None
_voice_active_task = None
VOICE_LAST_DEBUG = {
    "available": VOICE_TTS_AVAILABLE,
    "pyav": bool(_pyav_lib is not None),
    "status": "idle",
    "encoder": "",
    "mp3_bytes": 0,
    "packets": 0,
    "elapsed": 0.0,
    "error": "",
}


def _encode_mp3_to_opus_packets_pyav(mp3_path: str) -> list:
    """PyAV'ın gömülü gerçek Xiph libopus kodlayıcısıyla MP3'ü birebir 48kHz stereo 20ms (960 sample) Discord Opus paketlerine çevirir."""
    if _pyav_lib is None:
        raise RuntimeError("PyAV (av) paketi kurulu değil")
    packets = [b'\xf8\xff\xfe'] * 5  # Başlangıç sessizlik paketleri (Discord/DAVE ilk kare ısınması)
    in_container = _pyav_lib.open(mp3_path)
    try:
        resampler = _pyav_lib.AudioResampler(format='s16', layout='stereo', rate=48000)
        fifo = _pyav_lib.AudioFifo()
        enc = _pyav_lib.CodecContext.create('libopus', 'w')
        enc.rate = 48000
        enc.layout = 'stereo'
        enc.format = 's16'
        enc.bit_rate = 96000
        enc.time_base = fractions.Fraction(1, 48000)
        enc.open()

        pts = 0
        tb = fractions.Fraction(1, 48000)
        for frame in in_container.decode(audio=0):
            for rf in resampler.resample(frame):
                rf.pts = None
                fifo.write(rf)
                while fifo.samples >= 960:
                    chunk = fifo.read(960)
                    chunk.pts = pts
                    chunk.time_base = tb
                    pts += chunk.samples
                    for pkt in enc.encode(chunk):
                        b = bytes(pkt)
                        if b:
                            packets.append(b)
        # Resampler flush
        for rf in resampler.resample(None):
            rf.pts = None
            fifo.write(rf)
        while fifo.samples >= 960:
            chunk = fifo.read(960)
            chunk.pts = pts
            chunk.time_base = tb
            pts += chunk.samples
            for pkt in enc.encode(chunk):
                b = bytes(pkt)
                if b:
                    packets.append(b)
        if fifo.samples > 0:
            rem = fifo.read(fifo.samples)
            rem.pts = pts
            rem.time_base = tb
            for pkt in enc.encode(rem):
                b = bytes(pkt)
                if b:
                    packets.append(b)
        for pkt in enc.encode(None):
            b = bytes(pkt)
            if b:
                packets.append(b)
    finally:
        in_container.close()
    packets.extend([b'\xf8\xff\xfe'] * 5)
    return packets


def _make_preencoded_opus_source(opus_packets: list):
    """Önceden kodlanmış 20ms libopus paketlerini discord.py AudioPlayer'a doğrudan akıtan sıfır-subprocess kaynak."""
    class _PreEncodedOpusAudio(_discord_voice_lib.AudioSource):
        def __init__(self, pkts):
            self._pkts = pkts
            self._idx = 0

        def is_opus(self) -> bool:
            return True

        def read(self) -> bytes:
            if self._idx >= len(self._pkts):
                return b''
            data = self._pkts[self._idx]
            self._idx += 1
            return data

        def cleanup(self):
            self._pkts = []

    return _PreEncodedOpusAudio(opus_packets)


def _ensure_voice_primitives():
    global _voice_helper_ready, _voice_play_lock
    if _voice_helper_ready is None:
        _voice_helper_ready = asyncio.Event()
    if _voice_play_lock is None:
        _voice_play_lock = asyncio.Lock()


def _clean_tts_text(raw: str) -> str:
    txt = str(raw or '')
    txt = re.sub(r'https?://\S+', ' ', txt)
    txt = re.sub(r'<a?:[a-zA-Z0-9_]+:\d+>', ' ', txt)
    txt = re.sub(r'<[@#&!]*\d+>', ' ', txt)
    txt = re.sub(r'[*_`~#>\[\]]+', ' ', txt)
    txt = re.sub(r'\s+', ' ', txt).strip()
    return txt[:1800]


async def _start_voice_helper():
    """Sadece ses kanalına bağlanıp TTS okuyan hafif discord.py ses istemcisini başlatır."""
    global _voice_helper_client
    if not VOICE_TTS_AVAILABLE:
        return
    _ensure_voice_primitives()
    try:
        intents = _discord_voice_lib.Intents.none()
        intents.guilds = True
        intents.voice_states = True
        client = _discord_voice_lib.Client(intents=intents)

        @client.event
        async def on_ready():
            _ensure_voice_primitives()
            _voice_helper_ready.set()
            logging.info(f"🎙️ [VoiceTTS] Sesli konuşma motoru hazır ({client.user}, ses={TTS_DEFAULT_VOICE})")

        _voice_helper_client = client
        await client.start(BOT_TOKEN)
    except Exception as e:
        logging.error(f"[VoiceTTS] Voice helper hata: {e}")


async def _stop_and_leave_voice() -> tuple:
    global _voice_active_task
    if not VOICE_TTS_AVAILABLE or _voice_helper_client is None:
        return False, "Ses motoru aktif değil"
    if _voice_active_task and not _voice_active_task.done():
        _voice_active_task.cancel()
    left_any = False
    for vc in list(_voice_helper_client.voice_clients):
        try:
            if vc.is_playing():
                vc.stop()
            await vc.disconnect(force=True)
            left_any = True
        except Exception as e:
            logging.debug(f"[VoiceTTS] Disconnect err: {e}")
    return True, ("Ses kanalından çıkıldı" if left_any else "Bot zaten seste değil")


async def _encode_mp3_to_ogg_opus(mp3_path: str, ogg_path: str, ffmpeg_exe: str) -> tuple:
    """MP3 dosyasını Discord'un istediği 48kHz stereo Ogg/Opus formatına çevirir (önce libopus, yoksa FFmpeg yerleşik opus)."""
    attempts = [
        ('libopus', [ffmpeg_exe, '-y', '-i', mp3_path, '-vn', '-c:a', 'libopus', '-ar', '48000', '-ac', '2', '-b:a', '128k', '-f', 'ogg', ogg_path]),
        ('native_opus', [ffmpeg_exe, '-y', '-i', mp3_path, '-vn', '-c:a', 'opus', '-strict', '-2', '-ar', '48000', '-ac', '2', '-b:a', '128k', '-f', 'ogg', ogg_path]),
    ]
    last_err = ''
    for name, cmd in attempts:
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=30.0)
            if proc.returncode == 0 and os.path.exists(ogg_path) and os.path.getsize(ogg_path) > 400:
                logging.info(f"🎙️ [VoiceTTS] Opus encode OK ({name}, {os.path.getsize(ogg_path)} bytes)")
                return True, name
            err_tail = (stderr_b or b'').decode('utf-8', errors='ignore').strip()[-240:]
            last_err = f"{name} rc={proc.returncode}: {err_tail}"
            logging.warning(f"[VoiceTTS] Encode attempt failed: {last_err}")
        except Exception as e:
            last_err = f"{name} exc={e}"
            logging.warning(f"[VoiceTTS] Encode exc: {last_err}")
    return False, last_err


async def _voice_tts_runner(channel_id: str, spoken_text: str, voice_name: str, report_cid: str = '', http_client: httpx.AsyncClient = None):
    """Edge-TTS ile MP3 üretir, PyAV gerçek libopus ile 20ms Discord Opus paketlerine çevirir, ses kanalına girer ve okur."""
    _ensure_voice_primitives()
    clean_txt = _clean_tts_text(spoken_text)
    if not clean_txt:
        return
    ts_tag = int(time.time() * 1000)
    tmp_mp3 = os.path.join(tempfile.gettempdir(), f"egeva_tts_{ts_tag}.mp3")
    tmp_ogg = os.path.join(tempfile.gettempdir(), f"egeva_tts_{ts_tag}.ogg")
    vc = None
    err_to_report = ''
    VOICE_LAST_DEBUG.update({"status": "starting", "encoder": "", "mp3_bytes": 0, "packets": 0, "elapsed": 0.0, "error": ""})
    async with _voice_play_lock:
        try:
            # 1) Doğal Türkçe erkek sesi (edge-tts) ile MP3 üret
            comm = _edge_tts_lib.Communicate(clean_txt, voice=voice_name, rate='+0%')
            await asyncio.wait_for(comm.save(tmp_mp3), timeout=25.0)
            if not os.path.exists(tmp_mp3) or os.path.getsize(tmp_mp3) < 200:
                raise RuntimeError("TTS ses dosyası boş oluştu")
            VOICE_LAST_DEBUG["mp3_bytes"] = os.path.getsize(tmp_mp3)

            # 2) Öncelik: PyAV gömülü gerçek Xiph libopus -> doğrudan 20ms Opus paketleri (0 subprocess, 0 ses kesilmesi!)
            source = None
            enc_info = ''
            if _pyav_lib is not None:
                opus_packets = await asyncio.to_thread(_encode_mp3_to_opus_packets_pyav, tmp_mp3)
                if len(opus_packets) > 12:
                    source = _make_preencoded_opus_source(opus_packets)
                    enc_info = f"pyav_libopus({len(opus_packets)}pkts)"
                    VOICE_LAST_DEBUG["packets"] = len(opus_packets)

            if source is None and _imageio_ffmpeg_lib is not None:
                ffmpeg_exe = _imageio_ffmpeg_lib.get_ffmpeg_exe()
                enc_ok, f_info = await _encode_mp3_to_ogg_opus(tmp_mp3, tmp_ogg, ffmpeg_exe)
                if enc_ok:
                    source = _discord_voice_lib.FFmpegOpusAudio(tmp_ogg, executable=ffmpeg_exe, codec='copy')
                    enc_info = f"ffmpeg_{f_info}"
                else:
                    source = _discord_voice_lib.FFmpegPCMAudio(tmp_mp3, executable=ffmpeg_exe)
                    enc_info = "ffmpeg_pcm"

            if source is None:
                raise RuntimeError("Uygun Opus kodlayıcı bulunamadı (av / imageio-ffmpeg)")
            VOICE_LAST_DEBUG["encoder"] = enc_info

            # 3) Hedef ses kanalını bul ve bağlan
            ch = _voice_helper_client.get_channel(int(channel_id))
            if ch is None:
                ch = await _voice_helper_client.fetch_channel(int(channel_id))

            guild_obj = getattr(ch, 'guild', None)
            existing_vc = getattr(guild_obj, 'voice_client', None) if guild_obj else None
            if existing_vc and existing_vc.is_connected():
                if existing_vc.is_playing():
                    existing_vc.stop()
                if str(existing_vc.channel.id) != str(channel_id):
                    await existing_vc.move_to(ch)
                vc = existing_vc
            else:
                if existing_vc:
                    try:
                        await existing_vc.disconnect(force=True)
                    except Exception:
                        pass
                vc = await ch.connect(timeout=20.0, reconnect=False, self_deaf=True)

            loop = asyncio.get_running_loop()
            done_ev = asyncio.Event()
            play_err_box = []

            def _after_play(err):
                if err:
                    play_err_box.append(str(err))
                    logging.warning(f"[VoiceTTS] Playback err: {err}")
                loop.call_soon_threadsafe(done_ev.set)

            # DAVE E2EE MLS anahtar anlaşması için 1.2 sn bekle
            await asyncio.sleep(1.2)
            VOICE_LAST_DEBUG["status"] = "playing"
            t_start = time.time()
            vc.play(source, after=_after_play)
            logging.info(f"🎙️ [VoiceTTS] Oynatılıyor (vc={channel_id}, voice={voice_name}, enc={enc_info}, len={len(clean_txt)})")
            try:
                await asyncio.wait_for(done_ev.wait(), timeout=240.0)
            except asyncio.TimeoutError:
                if vc.is_playing():
                    vc.stop()
            elapsed = round(time.time() - t_start, 2)
            VOICE_LAST_DEBUG["elapsed"] = elapsed
            VOICE_LAST_DEBUG["status"] = "done"
            logging.info(f"🎙️ [VoiceTTS] Bitti (vc={channel_id}, süre={elapsed:.1f}s)")
            if play_err_box:
                err_to_report = f"Ses oynatma hatası: {play_err_box[0][:180]}"
            elif elapsed < 0.8:
                err_to_report = f"Ses dosyası anında kesildi ({elapsed:.2f}s, enc={enc_info})"
            await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            VOICE_LAST_DEBUG["status"] = "cancelled"
            if vc and vc.is_playing():
                vc.stop()
            raise
        except Exception as e:
            err_to_report = f"Ses hatası: {str(e)[:200]}"
            VOICE_LAST_DEBUG["status"] = "error"
            VOICE_LAST_DEBUG["error"] = err_to_report
            logging.error(f"[VoiceTTS] Runner hatası (vc={channel_id}): {e}")
        finally:
            if vc and vc.is_connected():
                try:
                    await vc.disconnect(force=True)
                except Exception:
                    pass
            for fp in (tmp_mp3, tmp_ogg):
                try:
                    if os.path.exists(fp):
                        os.remove(fp)
                except Exception:
                    pass
            if err_to_report and report_cid and http_client is not None:
                try:
                    await http_client.post(
                        f"https://discord.com/api/v10/channels/{report_cid}/messages",
                        headers={'Authorization': f'Bot {BOT_TOKEN}'},
                        json={'content': f"⚠️ [Ses Motoru] {err_to_report}"},
                        timeout=8.0
                    )
                except Exception:
                    pass


async def _trigger_voice_tts(channel_id: str, spoken_text: str, voice_name: str = TTS_DEFAULT_VOICE, report_cid: str = '', http_client: httpx.AsyncClient = None) -> tuple:
    global _voice_active_task
    if not VOICE_TTS_AVAILABLE:
        return False, "Ses kütüphaneleri yüklü değil"
    _ensure_voice_primitives()
    if not _voice_helper_ready.is_set():
        try:
            await asyncio.wait_for(_voice_helper_ready.wait(), timeout=12.0)
        except asyncio.TimeoutError:
            return False, "Ses motoru henüz hazır değil, birkaç saniye sonra tekrar dene"
    if _voice_active_task and not _voice_active_task.done():
        _voice_active_task.cancel()
    _voice_active_task = asyncio.create_task(_voice_tts_runner(channel_id, spoken_text, voice_name, report_cid, http_client))
    return True, f"speak_in_voice(vc={channel_id}, voice={voice_name})"


_C_USER_ID = '398238951753908225'
_C_FAV_GIF_URL = 'https://klipy.com/gifs/cat-ai-28'
_c_gif_last_reply_ts = {}  # channel_id -> last ts


async def handle_owner_ai_commander(msg: dict, http_client: httpx.AsyncClient):
    """Kurucu (OWNER_USER_ID) tam yetkili AI komutanı + Ege'nin sohbet/DM izni verdiği üyeler için salt sohbet modu."""
    author = msg.get('author') or {}
    if author.get('bot') or msg.get('webhook_id'):
        return
    author_id = str(author.get('id', ''))
    cid = str(msg.get('channel_id', ''))
    mid = str(msg.get('id', ''))
    content = (msg.get('content') or '').strip()
    is_dm = not bool(msg.get('guild_id'))
    if not cid or not mid:
        return

    # @C (mehmeet) chate favori kedi GIF'ini attığında etiketten bağımsız anında aynı GIF ile karşılık ver
    if not is_dm and author_id == _C_USER_ID:
        has_c_gif = ('klipy.com/gifs/cat-ai-28' in content.lower()) or any(
            'klipy.com/gifs/cat-ai-28' in str(em.get('url') or '').lower()
            for em in (msg.get('embeds') or []) if isinstance(em, dict)
        )
        if has_c_gif:
            now_ts = time.time()
            if (now_ts - _c_gif_last_reply_ts.get(cid, 0.0)) >= 3.0:
                _c_gif_last_reply_ts[cid] = now_ts
                try:
                    await http_client.post(
                        f"https://discord.com/api/v10/channels/{cid}/messages",
                        headers={'Authorization': f'Bot {BOT_TOKEN}'},
                        json={
                            'content': _C_FAV_GIF_URL,
                            'message_reference': {'message_id': mid, 'fail_if_not_exists': False}
                        },
                        timeout=10.0
                    )
                except Exception as ce:
                    logging.debug(f"[CGifEcho] reply err: {ce}")
            return

    author_uname = str(author.get('username') or '')
    author_gname = str(author.get('global_name') or author_uname or 'Üye')
    author_avatar = _discord_avatar_from_user(author)

    # DM geldiyse: admin panelde yapılan izin değişikliklerini anlık çek + gelen DM'yi her durumda logla
    if is_dm:
        if (time.time() - _last_mem_sync_ts) > 25.0:
            await _sync_ai_memory_from_remote(http_client)
        dm_log_txt = content
        if not dm_log_txt and msg.get('attachments'):
            dm_log_txt = msg['attachments'][0].get('url') or f"[{len(msg['attachments'])} ek dosya]"
        asyncio.create_task(_log_bot_dm_to_remote(
            http_client, author_id, author_uname, author_gname, author_avatar, 'in', dm_log_txt, 'dm_in'
        ))

    is_owner = (author_id == OWNER_USER_ID)
    if is_dm:
        is_allowed_guest = (not is_owner) and (author_id in ai_dm_allowed_users)
    else:
        is_allowed_guest = (not is_owner) and (author_id in ai_chat_allowed_users)
    if not is_owner and not is_allowed_guest:
        return  # Başka HİÇBİR kullanıcı için sıfır API maliyeti!

    # #egeva-bot kanalında veya alt başlıklarında çakışma olmasın (orada zaten AI destek çalışıyor)
    if not is_dm and (cid == EGEVA_BOT_CHANNEL_ID or cid in support_threads):
        return

    # Sunucu içinde tetikleyici: Bot etiketlenmiş VEYA botun mesajına yanıt verilmiş olmalı (DM'de etiket gerekmez!)
    ref_msg = msg.get('referenced_message') or {}
    if not is_dm:
        bot_mentioned = (f"<@{APPLICATION_ID}>" in content) or (f"<@!{APPLICATION_ID}>" in content)
        replied_to_bot = str((ref_msg.get('author') or {}).get('id', '')) == APPLICATION_ID
        if not bot_mentioned and not replied_to_bot:
            return

    if not GEMINI_API_KEY:
        return

    headers = {'Authorization': f'Bot {BOT_TOKEN}'}

    # --- İZİNLİ ÜYE (SALT SOHBET / SORU-CEVAP MODU - SIFIR YÖNETİM YETKİSİ) ---
    if is_allowed_guest:
        now_ts = time.time()
        dq = ai_guest_rate_tracker[author_id]
        while dq and (now_ts - dq[0]) > AI_GUEST_WINDOW_SEC:
            dq.popleft()
        if dq and (now_ts - dq[-1]) < AI_GUEST_COOLDOWN_SEC:
            return  # 8 sn spam koruması
        if len(dq) >= AI_GUEST_MAX_PER_WINDOW:
            last_warn = ai_guest_limit_notice_ts.get(author_id, 0.0)
            if (now_ts - last_warn) > 120.0:
                ai_guest_limit_notice_ts[author_id] = now_ts
                await http_client.post(
                    f"https://discord.com/api/v10/channels/{cid}/messages",
                    headers=headers,
                    json={
                        'content': '⏳ Çok hızlı gidiyorsun kanka, biraz soluklan 1-2 dakika sonra tekrar yaz.',
                        'message_reference': {'message_id': mid, 'fail_if_not_exists': False}
                    },
                    timeout=10.0
                )
            return
        dq.append(now_ts)

        try:
            await http_client.post(f"https://discord.com/api/v10/channels/{cid}/typing", headers=headers, timeout=5.0)
        except Exception:
            pass

        guest_hist = []
        recent_uids = []
        try:
            hr = await http_client.get(f"https://discord.com/api/v10/channels/{cid}/messages?limit=25", headers=headers, timeout=10.0)
            if hr.status_code == 200:
                for hm in reversed(hr.json()):
                    ha = hm.get('author') or {}
                    h_uid = str(ha.get('id', ''))
                    if h_uid and h_uid not in recent_uids:
                        recent_uids.append(h_uid)
                    h_name = ha.get('global_name') or ha.get('username') or 'Kullanıcı'
                    h_txt = (hm.get('content') or '').strip()[:350]
                    if not h_txt and hm.get('attachments'):
                        att_u = hm['attachments'][0].get('url') or ''
                        h_txt = f"[ek dosya: {att_u}]" if att_u else f"[{len(hm['attachments'])} ek dosya]"
                    guest_hist.append(f"{h_name} (id={h_uid}): {h_txt}")
        except Exception:
            pass

        member_obj = msg.get('member') or {}
        caller_name = member_obj.get('nick') or author.get('global_name') or author.get('username') or ai_chat_allowed_users.get(author_id, 'Üye')
        ref_line = ""
        if ref_msg:
            ra = ref_msg.get('author') or {}
            ref_uid = str(ra.get('id', ''))
            if ref_uid and ref_uid not in recent_uids:
                recent_uids.append(ref_uid)
            ref_txt = (ref_msg.get('content') or '').strip()[:350]
            if not ref_txt and ref_msg.get('attachments'):
                ref_txt = ref_msg['attachments'][0].get('url') or '[ek dosya]'
            ref_line = f"Yanıtladığı Mesaj ({ra.get('global_name') or ra.get('username')}, id={ref_uid}): {ref_txt}\n"

        guest_mem_block = _build_ai_memory_block(author_id, recent_uids, include_all_users=False)
        guest_short_mem = [f"{it['u']}: {it['q']}\nBot: {it['a']}" for it in guest_chat_memory[cid]]

        guest_prompt = (
            f"Konuşan Üye: {caller_name} (id={author_id})\n"
            f"{ref_line}"
            + (f"\n--- KALICI HAFIZA BANKASI (GERÇEK HAFIZAN - ASLA UNUTMA!) ---\n{guest_mem_block}\n" if guest_mem_block else "")
            + (f"\n--- SON KONUŞMA HAFIZASI ---\n" + "\n---\n".join(guest_short_mem) + "\n" if guest_short_mem else "")
            + f"\n--- KANALDAKİ SON MESAJLAR ---\n" + "\n".join(guest_hist) + "\n\n"
            + f"--- ÜYENİN MESAJI ---\n{content}"
        )
        guest_payload = {
            'systemInstruction': {'parts': [{'text': GUEST_AI_CHAT_SYSTEM_PROMPT}]},
            'contents': [{'role': 'user', 'parts': [{'text': guest_prompt}]}],
            'generationConfig': {
                'temperature': 0.5,
                'maxOutputTokens': 2048,
                'responseMimeType': 'application/json',
            }
        }
        reply_txt = ""
        guest_remembers = []
        guest_forgets = []
        async with httpx.AsyncClient(timeout=30.0) as ai_client:
            for model_name in GEMINI_MODELS:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
                try:
                    resp = await ai_client.post(url, json=guest_payload)
                    if resp.status_code == 200:
                        cands = resp.json().get('candidates') or []
                        if cands:
                            raw_txt = ''.join(
                                p.get('text', '')
                                for p in (cands[0].get('content', {}).get('parts') or [])
                                if p.get('text') and not p.get('thought')
                            ).strip()
                            if raw_txt:
                                clean_json = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_txt, flags=re.IGNORECASE).strip()
                                try:
                                    g_obj = json.loads(clean_json)
                                    if isinstance(g_obj, dict):
                                        reply_txt = str(g_obj.get('reply') or '').strip()
                                        if isinstance(g_obj.get('remember'), list):
                                            guest_remembers = g_obj['remember'][:3]
                                        if isinstance(g_obj.get('forget'), list):
                                            guest_forgets = g_obj['forget'][:3]
                                        if reply_txt:
                                            break
                                except Exception:
                                    # Yarım kesilmiş JSON'u asla ham halde Discord'a atma, sonraki modeli dene!
                                    logging.warning(f"[GuestAI] {model_name} truncated/invalid JSON: {clean_json[:120]}")
                                    continue
                    elif resp.status_code in (429, 503):
                        continue
                except Exception as ae:
                    logging.warning(f"[GuestAI] {model_name} err: {ae}")

        # İzinli üye sadece KENDİ kişisel hafızasını (favori GIF, lakap, hobi vb.) güncelleyebilir
        mem_changed = False
        for r_item in guest_remembers:
            ftxt = r_item.get('fact', '') if isinstance(r_item, dict) else str(r_item or '')
            if _add_ai_memory_fact(author_id, ftxt, name=caller_name):
                mem_changed = True
                logging.info(f"[GuestAI] Remembered for {caller_name}({author_id}): {ftxt[:100]}")
        for f_kw in guest_forgets:
            if _remove_ai_memory_fact(author_id, str(f_kw or '')) > 0:
                mem_changed = True
        if mem_changed:
            asyncio.create_task(_push_ai_memory_to_remote(http_client))

        if reply_txt:
            reply_txt = await _resolve_gif_placeholders_and_urls(reply_txt, content, http_client)
            guest_chat_memory[cid].append({'u': caller_name, 'q': content[:250], 'a': reply_txt[:400]})
            await http_client.post(
                f"https://discord.com/api/v10/channels/{cid}/messages",
                headers=headers,
                json={
                    'content': reply_txt[:1950],
                    'message_reference': {'message_id': mid, 'fail_if_not_exists': False}
                },
                timeout=10.0
            )
            if is_dm:
                asyncio.create_task(_log_bot_dm_to_remote(
                    http_client, author_id, author_uname, caller_name, author_avatar, 'out', reply_txt[:1950], 'ai_dm'
                ))
        return

    try:
        await http_client.post(f"https://discord.com/api/v10/channels/{cid}/typing", headers=headers, timeout=5.0)
    except Exception:
        pass

    # 1. Kanaldaki son 80 mesajı çek (son 30'unu akışta göster, tamamını hedef kişi analizi için tara)
    all_hist = []
    history_lines = []
    try:
        hr = await http_client.get(f"https://discord.com/api/v10/channels/{cid}/messages?limit=80", headers=headers, timeout=10.0)
        if hr.status_code == 200:
            all_hist = list(reversed(hr.json()))
            for hm in all_hist[-30:]:
                ha = hm.get('author') or {}
                h_uid = str(ha.get('id', ''))
                h_name = ha.get('global_name') or ha.get('username') or 'Kullanıcı'
                h_txt = (hm.get('content') or '').strip()[:300]
                if not h_txt and hm.get('attachments'):
                    h_txt = f"[{len(hm['attachments'])} ek dosya]"
                history_lines.append(f"[mid={hm.get('id')}] {h_name} (id={h_uid}): {h_txt}")
    except Exception as he:
        logging.debug(f"[OwnerCmd] History fetch error: {he}")

    # 2. Sunucu rolleri ve kanalları (kısa özet)
    roles_lines = []
    roles_name_by_id = {}
    channels_lines = []
    try:
        rr, cr = await asyncio.gather(
            http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/roles", headers=headers, timeout=8.0),
            http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers, timeout=8.0),
            return_exceptions=True
        )
        if not isinstance(rr, Exception) and rr.status_code == 200:
            rlist = sorted(rr.json(), key=lambda x: x.get('position', 0), reverse=True)
            for rl in rlist:
                roles_name_by_id[str(rl.get('id', ''))] = str(rl.get('name', ''))
            for rl in rlist[:80]:
                if rl.get('name') != '@everyone':
                    roles_lines.append(f"{rl.get('name')}={rl.get('id')}")
        if not isinstance(cr, Exception) and cr.status_code == 200:
            for ch in cr.json():
                if ch.get('type') in (0, 2, 5):
                    ctype = 'SES' if ch.get('type') == 2 else 'YAZI'
                    channels_lines.append(f"[{ctype}] {ch.get('name')}={ch.get('id')}")
    except Exception:
        pass

    # 2b. Hedef kişilerin (etiketlenen veya yanıtlanan) detaylı sunucu profili + son mesajları
    target_uids = []
    for m_u in (msg.get('mentions') or []):
        muid = str(m_u.get('id', ''))
        if muid and muid not in (APPLICATION_ID, OWNER_USER_ID) and muid not in target_uids:
            target_uids.append(muid)
    if ref_msg:
        r_uid = str((ref_msg.get('author') or {}).get('id', ''))
        if r_uid and r_uid not in (APPLICATION_ID, OWNER_USER_ID) and r_uid not in target_uids:
            target_uids.append(r_uid)
    # Eğer takip mesajıysa (ör. "sun artık") önceki hafızadan etiketlenen ID'yi de kontrol et
    if not target_uids and owner_cmd_memory[cid]:
        prev_blob = " ".join(x.get('q', '') for x in owner_cmd_memory[cid])
        for found_uid in re.findall(r'<@!?(\d{17,20})>', prev_blob):
            if found_uid not in (APPLICATION_ID, OWNER_USER_ID) and found_uid not in target_uids:
                target_uids.append(found_uid)

    dossiers = []
    for t_uid in target_uids[:2]:
        try:
            mr = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{t_uid}", headers=headers, timeout=6.0)
            if mr.status_code == 200:
                md = mr.json()
                mu = md.get('user') or {}
                m_roles = [roles_name_by_id.get(str(rid), str(rid)) for rid in (md.get('roles') or [])]
                joined = str(md.get('joined_at') or '')[:10]
                boost = str(md.get('premium_since') or '')[:10]
                created_ms = (int(t_uid) >> 22) + 1420070400000
                created_dt = datetime.datetime.fromtimestamp(created_ms / 1000.0, tz=datetime.timezone.utc).strftime('%Y-%m-%d')
                u_msgs = [
                    (hm.get('content') or '[ek dosya]').strip()[:180]
                    for hm in all_hist
                    if str((hm.get('author') or {}).get('id', '')) == t_uid and ((hm.get('content') or '').strip() or hm.get('attachments'))
                ][-15:]
                dossiers.append(
                    f"Kişi: {mu.get('global_name') or mu.get('username')} (@{mu.get('username')}, nick={md.get('nick') or '-'}, id={t_uid})\n"
                    f"  Hesap Açılış: {created_dt} | Sunucuya Katılım: {joined} | Boost: {boost or 'Yok'}\n"
                    f"  Rolleri ({len(m_roles)}): {', '.join(m_roles[:25]) or 'Yok'}\n"
                    f"  Bu kanaldaki son mesajları ({len(u_msgs)}): " + (" | ".join(u_msgs) if u_msgs else "Son 80 mesajda mesajı yok")
                )
        except Exception:
            pass

    # 3. Aktif ses durumu (voice_states boşsa Discord API'den Ege'nin anlık sesini çek)
    owner_voice_cid = str(voice_states.get(OWNER_USER_ID) or '')
    if not owner_voice_cid:
        try:
            vs_r = await http_client.get(
                f"https://discord.com/api/v10/guilds/{GUILD_ID}/voice-states/{OWNER_USER_ID}",
                headers=headers, timeout=5.0
            )
            if vs_r.status_code == 200:
                owner_voice_cid = str(vs_r.json().get('channel_id') or '')
        except Exception:
            pass
    voice_summary = []
    for v_uid, v_cid in list(voice_states.items()):
        if v_cid:
            voice_summary.append(f"uid={v_uid}@vc={v_cid}")

    # 4. Yanıtlanan mesaj, hafıza ve etiketler
    ref_info = ""
    if ref_msg:
        ra = ref_msg.get('author') or {}
        ref_info = f"Yanıtlanan Mesaj: [mid={ref_msg.get('id')}] {ra.get('username')} (id={ra.get('id')}): {(ref_msg.get('content') or '')[:300]}"
    mentions_info = ", ".join(
        f"{m.get('username')}(id={m.get('id')})"
        for m in (msg.get('mentions') or [])
        if str(m.get('id', '')) != APPLICATION_ID
    )
    mem_lines = [f"Ege: {it['q']}\nBot: {it['a']}" for it in owner_cmd_memory[cid]]
    allowed_summary = ", ".join(f"{lbl}(id={k})" for k, lbl in ai_chat_allowed_users.items()) or "Kimse yok (sadece Ege)"
    dm_allowed_summary = ", ".join(f"{lbl}(id={k})" for k, lbl in ai_dm_allowed_users.items()) or "Kimse yok (sadece Ege)"
    owner_ltm_block = _build_ai_memory_block(OWNER_USER_ID, target_uids, include_all_users=True)

    content_for_ai = re.sub(rf'<@!?{APPLICATION_ID}>', '', content).strip() or content
    primary_target_uid = target_uids[0] if target_uids else ''

    user_prompt = (
        f"Şu Anki Kanal ID: {cid} ({'ÖZEL DM' if is_dm else 'SUNUCU KANALI'})\n"
        f"Ege'nin Aktif Ses Kanalı ID: {owner_voice_cid or 'YOK'}\n"
        f"Aktif Sestekiler: {', '.join(voice_summary[:30]) or 'Kimse yok'}\n"
        f"Sunucu Sohbet İzni Olanlar: {allowed_summary}\n"
        f"DM'den Cevap İzni Olanlar: {dm_allowed_summary}\n"
        f"Etiketlenen Kişiler (bot hariç): {mentions_info or 'Yok'}\n"
        f"{ref_info}\n\n"
        + (f"--- KALICI HAFIZA BANKASI (GERÇEK HAFIZAN - ASLA UNUTMA!) ---\n{owner_ltm_block}\n\n" if owner_ltm_block else "")
        + (("--- HEDEF KİŞİ PROFİL & MESAJ DOSYASI ---\n" + "\n\n".join(dossiers) + "\n\n") if dossiers else "")
        + (("--- EGE İLE SON KONUŞMA HAFIZASI ---\n" + "\n---\n".join(mem_lines) + "\n\n") if mem_lines else "")
        + f"--- KANALLAR ---\n" + ", ".join(channels_lines[:50]) + "\n\n"
        + f"--- ROLLER (Ad=ID) ---\n" + ", ".join(roles_lines) + "\n\n"
        + f"--- SON MESAJ GEÇMİŞİ ---\n" + "\n".join(history_lines) + "\n\n"
        + f"--- EGE'NİN KOMUTU ---\n{content_for_ai}"
    )

    payload = {
        'systemInstruction': {'parts': [{'text': OWNER_COMMANDER_SYSTEM_PROMPT}]},
        'contents': [{'role': 'user', 'parts': [{'text': user_prompt}]}],
        'generationConfig': {
            'temperature': 0.3,
            'maxOutputTokens': 2400,
            'responseMimeType': 'application/json'
        }
    }

    parsed = None
    async with httpx.AsyncClient(timeout=35.0) as ai_client:
        for model_name in GEMINI_MODELS:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
            try:
                resp = await ai_client.post(url, json=payload)
                if resp.status_code == 200:
                    cands = resp.json().get('candidates') or []
                    if cands:
                        raw_txt = ''.join(
                            p.get('text', '')
                            for p in (cands[0].get('content', {}).get('parts') or [])
                            if p.get('text') and not p.get('thought')
                        ).strip()
                        if raw_txt:
                            clean_json = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_txt, flags=re.IGNORECASE).strip()
                            obj = json.loads(clean_json)
                            if isinstance(obj, dict):
                                parsed = obj
                                break
                elif resp.status_code in (429, 503):
                    continue
            except Exception as ae:
                logging.warning(f"[OwnerCmd] {model_name} err: {ae}")

    if not parsed:
        await http_client.post(
            f"https://discord.com/api/v10/channels/{cid}/messages",
            headers=headers,
            json={
                'content': '⚠️ Şu an AI servisi yanıt vermedi kanka, birazdan tekrar dene.',
                'message_reference': {'message_id': mid, 'fail_if_not_exists': False}
            },
            timeout=10.0
        )
        return

    actions = parsed.get('actions') or []
    reply_text = str(parsed.get('reply') or '').strip()
    failed_notes = []

    for act in actions[:8]:
        if isinstance(act, dict):
            ok, detail = await _execute_owner_action(act, cid, owner_voice_cid, http_client, default_target_uid=primary_target_uid)
            logging.info(f"[OwnerCmd] action={act.get('type')} ok={ok} detail={detail}")
            if not ok:
                failed_notes.append(detail)

    if failed_notes:
        fail_str = "\n⚠️ Yapılamayan: " + " | ".join(failed_notes)
        reply_text = (reply_text + fail_str).strip() if reply_text else ("⚠️ İşlem yapılamadı: " + " | ".join(failed_notes))

    if reply_text:
        reply_text = await _resolve_gif_placeholders_and_urls(reply_text, content, http_client)
        owner_cmd_memory[cid].append({'q': content[:300], 'a': reply_text[:500]})
        await http_client.post(
            f"https://discord.com/api/v10/channels/{cid}/messages",
            headers=headers,
            json={
                'content': reply_text[:1950],
                'message_reference': {'message_id': mid, 'fail_if_not_exists': False}
            },
            timeout=10.0
        )
        if is_dm:
            asyncio.create_task(_log_bot_dm_to_remote(
                http_client, author_id, author_uname, author_gname, author_avatar, 'out', reply_text[:1950], 'owner_dm'
            ))



# --- Ana Gateway Döngüsü ---

async def gateway_loop():
    uri = "wss://gateway.discord.gg/?v=10&encoding=json"
    
    # 1. Web sunucusunu başlat (Render sağlık kontrolü için)
    await start_web_server()

    async with ResilientDiscordClient(timeout=20.0) as http_client:
        await warm_cache(http_client)
        await _sync_ai_memory_from_remote(http_client)
        asyncio.create_task(_ensure_egeva_dbd_cache(http_client))
        await refresh_invites(http_client)
        mod_role_id, mod_role_status = await ensure_modva_role(http_client)
        if mod_role_id:
            logging.info(f"✅ ModVa rolü hazır: {mod_role_id}")
        else:
            logging.error(f"❌ ModVa rolü hazırlanamadı: {mod_role_status}")
        await sync_slash_commands(http_client)


        # YouTube egeva.tr senkronizasyon pinger (KESİNLİKLE doğrudan mesaj atmaz)
        asyncio.create_task(youtube_sync_pinger(http_client))
        asyncio.create_task(shrine_autopost_pinger(http_client))
        asyncio.create_task(xp_flush_loop(http_client))
        if VOICE_TTS_AVAILABLE:
            asyncio.create_task(_start_voice_helper())

        current_intents = FULL_INTENTS
        backoff = 2

        while True:
            try:
                GATEWAY_STATE["connected"] = False
                GATEWAY_STATE["intents"] = current_intents
                logging.info(f"Connecting to Discord Gateway WebSocket (Intents: {current_intents})...")
                async with websockets.connect(uri, max_size=25_000_000, ping_interval=20, ping_timeout=20) as ws:
                    hello = await asyncio.wait_for(ws.recv(), timeout=20.0)
                    hello_data = json.loads(hello)
                    heartbeat_interval = hello_data['d']['heartbeat_interval'] / 1000.0
                    GATEWAY_STATE["last_ack_ts"] = time.time()
                    GATEWAY_STATE["last_event_ts"] = time.time()

                    identify = {
                        "op": 2,
                        "d": {
                            "token": BOT_TOKEN,
                            "intents": current_intents,
                            "properties": {"os": "linux", "browser": "egeva_cloud", "device": "egeva_cloud"},
                            "presence": {
                                "activities": [{"name": "egeva.tr • Dead by Daylight", "type": 0}],
                                "status": "online",
                                "afk": False
                            }
                        }
                    }
                    await asyncio.wait_for(ws.send(json.dumps(identify)), timeout=15.0)
                    backoff = 2

                    async def heartbeat():
                        while True:
                            await asyncio.sleep(heartbeat_interval)
                            try:
                                await asyncio.wait_for(ws.send(json.dumps({"op": 1, "d": None})), timeout=10.0)
                            except Exception as hb_err:
                                logging.warning(f"Heartbeat send failed, closing zombie ws: {hb_err}")
                                try:
                                    await ws.close()
                                except Exception:
                                    pass
                                break

                    hb_task = asyncio.create_task(heartbeat())
                    recv_timeout = max(heartbeat_interval * 2.5, 95.0)
                    try:
                        while True:
                            raw_msg = await asyncio.wait_for(ws.recv(), timeout=recv_timeout)
                            GATEWAY_STATE["last_event_ts"] = time.time()
                            event = json.loads(raw_msg)
                            op, t, d = event.get('op'), event.get('t'), event.get('d')
                            if op == 11:
                                GATEWAY_STATE["last_ack_ts"] = time.time()
                            elif op == 7:
                                logging.info("Discord requested RECONNECT (op 7). Reconnecting...")
                                break
                            elif op == 9:
                                logging.warning("Discord sent INVALID_SESSION (op 9). Reconnecting...")
                                await asyncio.sleep(2)
                                break
                            elif op == 0:
                                if t == 'READY':
                                    GATEWAY_STATE["connected"] = True
                                    GATEWAY_STATE["last_ready_ts"] = time.time()
                                    GATEWAY_STATE["last_error"] = ""
                                    logging.info(f"✅ Gateway READY as {d.get('user', {}).get('username')} (ID: {d.get('user', {}).get('id')})")
                                    asyncio.create_task(catchup_missed_joins(http_client))
                                elif t == 'GUILD_CREATE':
                                    global voice_states_hydrated
                                    members_by_id = {str(m.get('user', {}).get('id', '')): m for m in d.get('members', []) if m.get('user')}
                                    voice_states.clear()
                                    voice_member_meta.clear()
                                    for vs in d.get('voice_states', []):
                                        voice_states[vs['user_id']] = vs['channel_id']
                                        update_voice_member_xp_state(vs, members_by_id.get(str(vs.get('user_id', ''))))
                                    voice_states_hydrated = True
                                    for ch in d.get('channels', []):
                                        cname = ch.get('name', '')
                                        cid_str = str(ch.get('id', ''))
                                        if cid_str and cid_str != EGEVA_BOT_CHANNEL_ID and ch.get('type') not in (10, 11, 12):
                                            non_support_channels.add(cid_str)
                                        if is_trigger_channel_obj(ch):
                                            trigger_channel_ids.add(ch['id'])
                                            active_temp_channels.discard(ch['id'])
                                        elif (
                                            ch.get('type') == 2
                                            and ch.get('parent_id') == CATEGORY_ID
                                            and not is_permanent_voice_channel(ch['id'], cname)
                                            and cname.endswith("Odası")
                                        ):
                                            active_temp_channels.add(ch['id'])
                                    asyncio.create_task(cleanup_orphaned_voice_channels(http_client))
                                elif t in ('CHANNEL_CREATE', 'CHANNEL_UPDATE'):
                                    if is_trigger_channel_obj(d):
                                        trigger_channel_ids.add(d['id'])
                                        active_temp_channels.discard(d['id'])
                                    asyncio.create_task(check_anti_nuke(t, d, http_client))
                                elif t == 'THREAD_UPDATE':
                                    asyncio.create_task(handle_support_thread_update(d, http_client))
                                elif t == 'THREAD_DELETE':
                                    if str(d.get('parent_id', '')) == EGEVA_BOT_CHANNEL_ID and d.get('id'):
                                        asyncio.create_task(_delete_support_thread_and_starter(str(d['id']), http_client))
                                elif t == 'GUILD_MEMBER_ADD':
                                    asyncio.create_task(handle_member_join(d, http_client))
                                elif t == 'GUILD_MEMBER_REMOVE':
                                    asyncio.create_task(handle_member_leave(d, http_client))
                                    asyncio.create_task(check_anti_nuke('MEMBER_KICK', d, http_client))
                                elif t in ('INVITE_CREATE', 'INVITE_DELETE'):
                                    asyncio.create_task(refresh_invites(http_client))
                                elif t == 'VOICE_STATE_UPDATE':
                                    uid, new_cid = d.get('user_id'), d.get('channel_id')
                                    old_cid = voice_states.get(uid)
                                    voice_states[uid] = new_cid
                                    update_voice_member_xp_state(d)
                                    if new_cid in trigger_channel_ids:
                                        asyncio.create_task(create_temp_voice(uid, d.get('member', {}), http_client))
                                    if old_cid and old_cid != new_cid:
                                        rem = sum(1 for u, c in voice_states.items() if c == old_cid)
                                        if rem == 0 and old_cid in active_temp_channels:
                                            asyncio.create_task(check_and_delete_empty_channel(old_cid, http_client))
                                elif t == 'MESSAGE_CREATE':
                                    if not d.get('guild_id'):
                                        asyncio.create_task(handle_owner_ai_commander(d, http_client))
                                    else:
                                        cache_message(d)
                                        track_chat_xp(d)
                                        asyncio.create_task(handle_message_security(d, http_client))
                                        asyncio.create_task(handle_p100_submission(d, http_client))
                                        asyncio.create_task(handle_owner_ai_commander(d, http_client))
                                        asyncio.create_task(handle_ai_support_message(d, http_client))
                                        if d.get('attachments'):
                                            asyncio.create_task(precache_attachments(d['id'], d['attachments'], http_client))
                                elif t in ('CHANNEL_DELETE', 'GUILD_ROLE_CREATE', 'GUILD_ROLE_DELETE', 'GUILD_BAN_ADD', 'WEBHOOKS_UPDATE'):
                                    asyncio.create_task(check_anti_nuke(t, d, http_client))
                                elif t == 'MESSAGE_UPDATE':
                                    asyncio.create_task(handle_message_update(d, http_client))
                                elif t == 'MESSAGE_DELETE':
                                    asyncio.create_task(handle_message_delete(d, http_client))
                                elif t == 'INTERACTION_CREATE':
                                    asyncio.create_task(handle_interaction(d, http_client))
                    finally:
                        GATEWAY_STATE["connected"] = False
                        hb_task.cancel()

            except websockets.exceptions.ConnectionClosedError as cce:
                GATEWAY_STATE["connected"] = False
                GATEWAY_STATE["reconnects"] += 1
                GATEWAY_STATE["last_error"] = str(cce)
                if cce.rcvd and cce.rcvd.code == 4014:
                    if current_intents == FULL_INTENTS:
                        current_intents = FALLBACK_INTENTS
                        await asyncio.sleep(1)
                        continue
                logging.error(f"Gateway closed [{cce}]. Reconnecting in {backoff}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30)
            except Exception as e:
                GATEWAY_STATE["connected"] = False
                GATEWAY_STATE["reconnects"] += 1
                GATEWAY_STATE["last_error"] = repr(e)
                logging.error(f"Gateway error: {e}. Reconnecting in {backoff}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30)

if __name__ == '__main__':
    logging.info("Starting Egeva Bot Cloud Edition...")
    try:
        asyncio.run(gateway_loop())
    except KeyboardInterrupt:
        pass
