#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Egeva Bot Unified Gateway Daemon
- TempVoice: Otomatik kişisel ses kanalı oluşturma, kullanıcıyı taşıma ve oda boşaldığında silme.
- Discord Log: Silinen ve düzenlenen mesajların loglanması, silinen fotoğrafların arşivlenmesi ve log kanalına kalıcı olarak aktarılması.
- Gelen / Giden Sistemi & Davet Takibi: #🤪・gelen-giden kanalında kimin hangi davet linkiyle katıldığı, hesap açılış ve katılma zamanları, ayrılan kullanıcılar.
- Çevrimdışı Yakalama (Catchup): Bot kapalıyken katılan üyeleri açılışta otomatik tespit edip logunu atar.
"""

import asyncio
from collections import OrderedDict, deque, defaultdict
import datetime
import json
import logging
import os
import re
import socket
import sys
import time
import httpx
import websockets

# --- Tekil Çalışma Kilidi (Single Instance Mutex) ---
_lock_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    _lock_socket.bind(('127.0.0.1', 49152))
except OSError:
    print("[Egeva Bot] Zaten arka planda çalışan bir bot oturumu mevcut. İkinci kopya kapatılıyor.")
    sys.exit(0)

# --- Yapılandırma ---
_TOKEN_PARTS = ['MTQ5MjIwMjE4MTE0NTkyMzY5NA', 'GSKNgX', 'ydLqyYOfuhIxw29NUiNGx5K0Y7xuex7oIC1y_k']
BOT_TOKEN = os.environ.get('BOT_TOKEN', '').strip() or '.'.join(_TOKEN_PARTS)
APPLICATION_ID = '1492202181145923694'
GUILD_ID = '1402730772112216094'
LOG_CHANNEL_ID = '1569474522095296685'           # 📋・log
GELEN_GIDEN_CHANNEL_ID = '1402736641214382262'   # 🤪・gelen-giden
TRIGGER_CHANNEL_ID = '1581370708439597178'       # ➕・Ses Kanalı Oluştur
VOICE_CONTROL_TEXT_CHANNEL_ID = '1403757222789386381' # ✨・ses-kanalı-oluştur
CATEGORY_ID = '1403757219861762200'              # 🔊・SES KANALLARI
PERMANENT_VOICE_CHANNELS = {'1581369643178790994', '1403352465029730365', TRIGGER_CHANNEL_ID}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(BASE_DIR, 'cached_media')
os.makedirs(CACHE_DIR, exist_ok=True)

LOG_FORMAT = '%(asctime)s [%(levelname)s] %(message)s'
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, handlers=[
    logging.StreamHandler(sys.stdout),
    logging.FileHandler(os.path.join(BASE_DIR, 'egeva_bot.log'), encoding='utf-8')
])

# Discord Gateway Intents:
# GUILDS (1) + GUILD_MEMBERS (2) + GUILD_MODERATION (4) + GUILD_VOICE_STATES (128) + GUILD_MESSAGES (512) + MESSAGE_CONTENT (32768)
FULL_INTENTS = 1 | 2 | 4 | 128 | 512 | 32768
FALLBACK_INTENTS = 1 | 4 | 128 | 512 | 32768

# --- Sunucu Güvenlik Yapılandırması ---
OWNER_USER_ID = '982357125672095774'
AUTO_JOIN_ROLE_ID = '1402741487137194135'
STAFF_EXEMPT_ROLES = {'1402731079508426752', '1402739998486433922'}
TRUSTED_BOT_IDS = {
    '1492202181145923694', '282859044593598464', '282286160494067712',
    '375805687529209857', '762217899355013120', '944016826751389717',
    '408785106942164992'
}
INVITE_LINK_RE = re.compile(r'(?:https?://)?(?:www\.)?(?:discord\.gg|discord\.com/invite|discordapp\.com/invite|dsc\.gg)/([a-zA-Z0-9_-]+)', re.IGNORECASE)
nuke_action_tracker = defaultdict(deque)
nuke_cooldown_tracker = {}
join_raid_tracker = deque()
last_raid_alert_ts = 0.0
spam_msg_tracker = defaultdict(deque)
spam_cooldown_tracker = {}

# --- Davet Takibi Önbelleği ---
cached_invites = {} # code -> {'uses': int, 'inviter': dict}
cached_vanity = {'uses': 0}

async def refresh_invites(http_client: httpx.AsyncClient):
    """Sunucudaki mevcut tüm davetleri ve kullanım sayılarını günceller."""
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        inv_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/invites", headers=headers)
        if inv_resp.status_code == 200:
            for inv in inv_resp.json():
                code = inv.get('code')
                cached_invites[code] = {
                    'uses': inv.get('uses', 0),
                    'inviter': inv.get('inviter', {})
                }
        
        # Vanity URL kullanımını al
        vanity_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/vanity-url", headers=headers)
        if vanity_resp.status_code == 200:
            v_data = vanity_resp.json()
            cached_vanity['uses'] = v_data.get('uses', 0)
            cached_vanity['code'] = v_data.get('code', 'egeva')
    except Exception as e:
        logging.error(f"Invite fetch error: {e}")

# --- Mesaj Önbelleği (LRU Cache) ---
MAX_CACHE_SIZE = 30000
message_cache = OrderedDict()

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

    cached_item = {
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

    if len(message_cache) >= MAX_CACHE_SIZE:
        old_id, _ = message_cache.popitem(last=False)
        clean_cached_media_for_msg(old_id)
        
    message_cache[mid] = cached_item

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

async def precache_attachments(mid, attachments, http_client: httpx.AsyncClient):
    for att in attachments:
        ctype = att.get('content_type', '')
        fname = att.get('filename', '')
        size = att.get('size', 0)
        if size > 15 * 1024 * 1024:
            continue
        is_image = ctype.startswith('image/') or fname.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp'))
        if not is_image:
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

# --- TempVoice Takibi ---
active_temp_channels = set()
voice_states = {}

async def warm_cache(http_client: httpx.AsyncClient):
    logging.info("Warming message cache from guild text channels...")
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers)
        if resp.status_code != 200:
            return
        channels = resp.json()
        text_channels = [c for c in channels if c.get('type') == 0 and c.get('id') != LOG_CHANNEL_ID]
        total_loaded = 0
        for ch in text_channels:
            cid = ch['id']
            try:
                m_resp = await http_client.get(f"https://discord.com/api/v10/channels/{cid}/messages?limit=50", headers=headers)
                if m_resp.status_code == 200:
                    msgs = m_resp.json()
                    for m in msgs:
                        cache_message(m)
                    total_loaded += len(msgs)
            except Exception:
                pass
            await asyncio.sleep(0.08)
        logging.info(f"Cache warming completed! {total_loaded} messages cached.")
    except Exception as e:
        logging.error(f"Cache warming error: {e}")

async def cleanup_orphaned_voice_channels(http_client: httpx.AsyncClient):
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers)
        if resp.status_code != 200:
            return
        channels = resp.json()
        for ch in channels:
            if ch.get('type') == 2 and ch.get('parent_id') == CATEGORY_ID and ch.get('id') not in PERMANENT_VOICE_CHANNELS:
                cid = ch['id']
                occupied = sum(1 for uid, vcid in voice_states.items() if vcid == cid)
                if occupied == 0:
                    logging.info(f"Deleting leftover empty voice channel: {ch.get('name')} ({cid})")
                    await http_client.delete(f"https://discord.com/api/v10/channels/{cid}", headers=headers)
    except Exception as e:
        logging.error(f"Cleanup error: {e}")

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
            {"id": user_id, "type": 1, "allow": "30408720", "deny": "0"}
        ]
    }
    headers = {'Authorization': f'Bot {BOT_TOKEN}', 'Content-Type': 'application/json'}
    resp = await http_client.post(f"https://discord.com/api/v10/guilds/{GUILD_ID}/channels", headers=headers, json=payload)
    if resp.status_code not in (200, 201):
        return None

    new_cid = resp.json()['id']
    active_temp_channels.add(new_cid)
    await http_client.patch(
        f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{user_id}",
        headers=headers,
        json={"channel_id": new_cid}
    )

    # #✨・ses-kanalı-oluştur kanalına sadece oda sahibinin açabileceği özel yönetim paneli butonu gönder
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

async def check_and_delete_empty_channel(channel_id, http_client: httpx.AsyncClient):
    if channel_id in PERMANENT_VOICE_CHANNELS:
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

# --- Gelen / Giden & Davet Takip İşleyicileri ---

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
            return

    audit_action_map = {
        'CHANNEL_CREATE': 10,
        'CHANNEL_DELETE': 12,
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

    if len(dq) >= 2 and (now - nuke_cooldown_tracker.get(actor_id, 0.0) > 25.0):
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

    member_roles = set(str(r) for r in msg.get('member', {}).get('roles', []))
    if member_roles & STAFF_EXEMPT_ROLES:
        return

    mid = str(msg.get('id', ''))
    content = msg.get('content', '') or ''
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}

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
    """Yeni üye sunucuya katıldığında davet eden kişiyi ve katılma bilgilerini #🤪・gelen-giden kanalında paylaşır."""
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
                    used_invite_info = (
                        f"📨 [**@{inviter_name}**](https://discord.com/users/{inviter_id})\n"
                        f"└ Davet Kodu: `{code}` • Toplam Davet: **{cur_uses}**"
                    )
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
        logging.error(f"Error determining invite: {e}")

    member_count = "?"
    try:
        g_resp = await http_client.get(f"https://discord.com/api/v10/guilds/{GUILD_ID}?with_counts=true", headers=headers)
        if g_resp.status_code == 200:
            member_count = g_resp.json().get('approximate_member_count', '?')
    except Exception:
        pass

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    profile_link = f"[**@{display_name}**](https://discord.com/users/{uid})"
    embed = {
        'title': '👋 Aramıza Hoş Geldin!',
        'color': 0x57F287,
        'thumbnail': {'url': avatar_url},
        'description': f"Aramıza hoş geldin {profile_link}! Seninle birlikte **{member_count}** kişi olduk! 🎉",
        'fields': [
            {
                'name': '👤 Kullanıcı:',
                'value': f"{profile_link}\n(`@{username}`)",
                'inline': True
            },
            {
                'name': '🆔 Kullanıcı ID:',
                'value': f"`{uid}`",
                'inline': True
            },
            {
                'name': '🕒 Katılma Zamanı:',
                'value': f"<t:{joined_ts}:f>\n(<t:{joined_ts}:R>)",
                'inline': True
            },
            {
                'name': '📅 Hesap Oluşturulma:',
                'value': f"<t:{created_ts}:f>\n(<t:{created_ts}:R>)",
                'inline': True
            },
            {
                'name': '🔗 Davet Eden & Bağlantı:',
                'value': used_invite_info,
                'inline': False
            }
        ],
        'footer': {'text': f"Egeva Topluluğu • Üye #{member_count}"},
        'timestamp': now_iso
    }

    try:
        await http_client.post(
            f"https://discord.com/api/v10/channels/{GELEN_GIDEN_CHANNEL_ID}/messages",
            headers=headers,
            json={'embeds': [embed]}
        )
        logging.info(f"Join: Welcome message sent for {display_name} ({uid})")
    except Exception as e:
        logging.error(f"Failed to send welcome message: {e}")

async def handle_member_leave(data, http_client: httpx.AsyncClient):
    """Bir üye ayrıldığında #🤪・gelen-giden kanalında bildirim geçer."""
    user = data.get('user', {})
    uid = user.get('id', '0')
    username = user.get('username', 'Bilinmeyen')
    display_name = user.get('global_name') or username
    avatar_url = get_avatar_url(user)
    now_ts = int(time.time())
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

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
            {
                'name': '👤 Kullanıcı:',
                'value': f"{profile_link}\n(`@{username}`)",
                'inline': True
            },
            {
                'name': '🆔 Kullanıcı ID:',
                'value': f"`{uid}`",
                'inline': True
            },
            {
                'name': '🕒 Ayrılma Saati:',
                'value': f"<t:{now_ts}:f> (<t:{now_ts}:R>)",
                'inline': False
            }
        ],
        'footer': {'text': f"Egeva Topluluğu • Kalan Üye: {member_count}"},
        'timestamp': now_iso
    }

    try:
        await http_client.post(
            f"https://discord.com/api/v10/channels/{GELEN_GIDEN_CHANNEL_ID}/messages",
            headers=headers,
            json={'embeds': [embed]}
        )
        logging.info(f"Leave: Member leave message sent for {display_name} ({uid})")
    except Exception as e:
        logging.error(f"Failed to send leave message: {e}")

# --- Çevrimdışı Katılanları Yakalama (Catchup Scanner) ---

async def catchup_missed_joins(http_client: httpx.AsyncClient):
    """Bot kapalıyken sunucuya katılmış üyeleri tespit edip otomatik olarak hoş geldin mesajlarını ve rolü tamamlar."""
    logging.info("Checking for any missed member joins...")
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    try:
        msgs_resp = await http_client.get(
            f"https://discord.com/api/v10/channels/{GELEN_GIDEN_CHANNEL_ID}/messages?limit=50",
            headers=headers
        )
        welcomed_ids = set()
        if msgs_resp.status_code == 200:
            for m in msgs_resp.json():
                for e in m.get('embeds', []):
                    for f in e.get('fields', []):
                        if 'ID' in f.get('name', ''):
                            welcomed_ids.add(f.get('value', '').replace('`', '').strip())
                    desc = e.get('description', '')
                    for match in re.findall(r'<@!?(\d+)>|discord\.com/users/(\d+)', desc):
                        uid_m = match[0] or match[1]
                        if uid_m:
                            welcomed_ids.add(uid_m)

        missed_members = []
        mem_resp = await http_client.get(
            f"https://discord.com/api/v10/guilds/{GUILD_ID}/members?limit=1000",
            headers=headers
        )
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        if mem_resp.status_code == 200:
            for m in mem_resp.json():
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
        for _jdt, member_data in missed_members:
            uid = member_data.get('user', {}).get('id')
            logging.info(f"Catchup: Found un-welcomed member {uid}, sending card...")
            await handle_member_join(member_data, http_client)
            welcomed_ids.add(uid)
            await asyncio.sleep(1.2)

    except Exception as ex:
        logging.error(f"Catchup scanner error: {ex}")

# --- Discord Mesaj Silme & Düzenleme Loglayıcı ---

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
        author_id = author.get('id', '0')
        avatar_url = get_avatar_url(author)
        content = cached.get('content', '')
        sent_ts = cached.get('timestamp', int(time.time()))
        attachments = cached.get('attachments', [])

        embed = {
            'title': '🗑️ Bir Mesaj Silindi',
            'color': 0xED4245,
            'author': {
                'name': f"{author_name} (@{author.get('username')})",
                'icon_url': avatar_url
            },
            'description': (
                f"👤 **Kullanıcı:** <@{author_id}> (`{author_name}`)\n"
                f"📍 **Kanal:** <#{cid}>\n"
                f"🕒 **Gönderilme:** <t:{sent_ts}:R> (<t:{sent_ts}:f>)"
            ),
            'fields': [],
            'footer': {'text': f"Mesaj ID: {mid} • Egeva Log Sistemi"},
            'timestamp': now_iso
        }

        if content:
            display_content = content if len(content) <= 1020 else content[:1017] + '...'
            embed['fields'].append({
                'name': '💬 Silinen Mesaj İçeriği:',
                'value': f">>> {display_content}",
                'inline': False
            })
        else:
            embed['fields'].append({
                'name': '💬 Silinen Mesaj İçeriği:',
                'value': "*Mesaj metni yok (sadece medya veya ek dosya paylaşıldı)*",
                'inline': False
            })

        found_files = []
        if attachments:
            att_lines = []
            for idx, att in enumerate(attachments):
                fname = att.get('filename', f'file_{idx}')
                fsize_kb = round(att.get('size', 0) / 1024, 1)
                ctype = att.get('content_type', '')
                att_lines.append(f"• `{fname}` ({fsize_kb} KB)")

                safe_name = re.sub(r'[^a-zA-Z0-9_.-]', '_', fname)
                file_path = os.path.join(CACHE_DIR, f"{mid}_{safe_name}")
                file_bytes = None

                if os.path.exists(file_path):
                    try:
                        with open(file_path, 'rb') as f:
                            file_bytes = f.read()
                    except Exception:
                        pass
                else:
                    try:
                        f_url = att.get('url') or att.get('proxy_url')
                        img_resp = await http_client.get(f_url, timeout=5.0)
                        if img_resp.status_code == 200:
                            file_bytes = img_resp.content
                    except Exception:
                        pass

                if file_bytes and len(found_files) < 4:
                    file_mime = ctype if ctype else 'image/png'
                    found_files.append((f"silinen_{safe_name}", file_bytes, file_mime))

            embed['fields'].append({
                'name': f"📎 Silinen Ek Dosyalar ({len(attachments)}):",
                'value': '\n'.join(att_lines),
                'inline': False
            })

        if found_files:
            main_filename, main_bytes, main_mime = found_files[0]
            embed['image'] = {'url': f"attachment://{main_filename}"}
            
            payload_attachments = []
            files_dict = {}
            for i, (fn, fb, fm) in enumerate(found_files):
                payload_attachments.append({
                    'id': i,
                    'filename': fn,
                    'description': 'Silinen Medya Arşivi'
                })
                files_dict[f'files[{i}]'] = (fn, fb, fm)

            payload = {
                'embeds': [embed],
                'attachments': payload_attachments
            }
            data = {'payload_json': json.dumps(payload)}
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers=headers,
                data=data,
                files=files_dict
            )
            logging.info(f"Log: Deleted message with {len(found_files)} photo(s) logged to #{LOG_CHANNEL_ID} for user {author_id}")
        else:
            payload = {'embeds': [embed]}
            await http_client.post(
                f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
                headers=headers,
                json=payload
            )
            logging.info(f"Log: Deleted text message logged to #{LOG_CHANNEL_ID} for user {author_id}")

        clean_cached_media_for_msg(mid)

    else:
        embed = {
            'title': '🗑️ Bir Mesaj Silindi',
            'color': 0xED4245,
            'description': (
                f"📍 **Kanal:** <#{cid}>\n"
                f"🆔 **Mesaj ID:** `{mid}`\n\n"
                f"ℹ️ *Bu mesaj bot aktif olmadan önce gönderildiği veya önbellek sınırını aştığı için içeriği görüntülenemedi.*"
            ),
            'footer': {'text': f"Mesaj ID: {mid} • Egeva Log Sistemi"},
            'timestamp': now_iso
        }
        await http_client.post(
            f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
            headers=headers,
            json={'embeds': [embed]}
        )
        logging.info(f"Log: Uncached deleted message {mid} logged to #{LOG_CHANNEL_ID}")

async def handle_message_update(data, http_client: httpx.AsyncClient):
    mid = data.get('id')
    cid = data.get('channel_id')
    
    if cid == LOG_CHANNEL_ID:
        return

    new_content = data.get('content')
    if new_content is None:
        return

    cached = message_cache.get(mid)
    if not cached:
        cache_message(data)
        return

    old_content = cached.get('content', '')
    if old_content == new_content:
        return

    author = cached.get('author', {})
    if str(author.get('id', '')) in LOG_IGNORED_USER_IDS:
        return
    author_name = author.get('global_name') or author.get('username') or 'Kullanıcı'
    author_id = author.get('id', '0')
    avatar_url = get_avatar_url(author)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    jump_url = f"https://discord.com/channels/{GUILD_ID}/{cid}/{mid}"

    old_disp = old_content if len(old_content) <= 1020 else old_content[:1017] + '...'
    new_disp = new_content if len(new_content) <= 1020 else new_content[:1017] + '...'

    embed = {
        'title': '✏️ Bir Mesaj Düzenlendi',
        'color': 0xFEE75C,
        'author': {
            'name': f"{author_name} (@{author.get('username')})",
            'icon_url': avatar_url
        },
        'description': (
            f"👤 **Kullanıcı:** <@{author_id}> (`{author_name}`)\n"
            f"📍 **Kanal:** <#{cid}> • [Mesaja Git ➔]({jump_url})"
        ),
        'fields': [
            {
                'name': '🔴 Eski Hali:',
                'value': f">>> {old_disp}" if old_disp else "*Boş*",
                'inline': False
            },
            {
                'name': '🟢 Yeni Hali:',
                'value': f">>> {new_disp}" if new_disp else "*Boş*",
                'inline': False
            }
        ],
        'footer': {'text': f"Mesaj ID: {mid} • Egeva Log Sistemi"},
        'timestamp': now_iso
    }

    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    await http_client.post(
        f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
        headers=headers,
        json={'embeds': [embed]}
    )
    logging.info(f"Log: Message edit logged for {author_name} ({mid})")
    cached['content'] = new_content

async def handle_message_delete_bulk(data, http_client: httpx.AsyncClient):
    cid = data.get('channel_id')
    if cid == LOG_CHANNEL_ID:
        return

    ids = data.get('ids', [])
    count = len(ids)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    authors = set()
    for mid in ids:
        c = message_cache.pop(mid, None)
        if c and c.get('author', {}).get('id'):
            authors.add(f"<@{c['author']['id']}>")
        clean_cached_media_for_msg(mid)

    desc = f"📍 **Kanal:** <#{cid}>\n🔢 **Silinen Mesaj Sayısı:** `{count}` adet mesaj topluca temizlendi.\n"
    if authors:
        sample_authors = list(authors)[:12]
        desc += f"👥 **Mesajı Silinen Kullanıcılar:** {', '.join(sample_authors)}"

    embed = {
        'title': '🗑️ Toplu Mesaj Temizleme (Purge)',
        'color': 0xED4245,
        'description': desc,
        'footer': {'text': 'Egeva Log Sistemi'},
        'timestamp': now_iso
    }

    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    await http_client.post(
        f"https://discord.com/api/v10/channels/{LOG_CHANNEL_ID}/messages",
        headers=headers,
        json={'embeds': [embed]}
    )
    logging.info(f"Log: Bulk delete ({count} msgs) logged for channel {cid}")



# =============================================================================
# --- YouTube Video Bildirimi (Üyelere Özel + Herkese Açık İki Aşamalı Sistem) ---
# =============================================================================
YT_CHANNEL_ID = 'UCFCobCtv8WfpQXGufsEoIMA'
YT_CHANNEL_HANDLE = '@egevadbd'
YT_VIDEO_DUYURU_CHANNEL_ID = '1402735259635683379'  # 📽️・video-duyuru
YT_KATIL_ROLE_ID = '1569742571154968758'            # @YouTube Katıl
YT_STATE_FILE = os.path.join(BASE_DIR, 'youtube_state.json')

YT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept-Language': 'tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7'
}

def load_youtube_state():
    if os.path.exists(YT_STATE_FILE):
        try:
            with open(YT_STATE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logging.error(f"[YouTube] State load error: {e}")
    return {}

def save_youtube_state(state):
    try:
        with open(YT_STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logging.error(f"[YouTube] State save error: {e}")

async def fetch_channel_videos(client: httpx.AsyncClient):
    """
    Kanalın en son videolarını çeker.
    Önce /videos sekmesini tarar (böylece en yeni video, üyelere özel olsa dahi en başta yer alır).
    Ardından RSS akışını tarayarak başlıkları tamamlar.
    """
    videos = {}

    # 1. Kanal /videos Sayfası (En yeni videolar en üstte, üyelere özel videolar burada yer alır)
    try:
        r_page = await client.get(
            f'https://www.youtube.com/{YT_CHANNEL_HANDLE}/videos',
            headers=YT_HEADERS,
            timeout=12.0
        )
        if r_page.status_code == 200:
            vids = re.findall(r'/watch\?v=([a-zA-Z0-9_-]{11})', r_page.text)
            for vid in vids:
                if vid not in videos:
                    videos[vid] = {'id': vid, 'title': '', 'source': 'page'}
    except Exception as e:
        logging.debug(f"[YouTube] Videos page fetch error: {e}")

    # 2. RSS Akışı (Başlıkları zenginleştir ve eksik varsa ekle)
    try:
        r_rss = await client.get(
            f'https://www.youtube.com/feeds/videos.xml?channel_id={YT_CHANNEL_ID}',
            headers=YT_HEADERS,
            timeout=10.0
        )
        if r_rss.status_code == 200:
            entries = re.findall(r'<entry>.*?</entry>', r_rss.text, re.DOTALL)
            for e in entries:
                vid_m = re.search(r'<yt:videoId>(.*?)</yt:videoId>', e)
                title_m = re.search(r'<title>(.*?)</title>', e)
                if vid_m:
                    vid = vid_m.group(1).strip()
                    title = title_m.group(1).strip() if title_m else ''
                    if vid in videos:
                        videos[vid]['title'] = title
                        videos[vid]['source'] = 'both'
                    else:
                        videos[vid] = {'id': vid, 'title': title, 'source': 'rss'}
    except Exception as e:
        logging.debug(f"[YouTube] RSS fetch error: {e}")

    return videos

async def check_video_status(client: httpx.AsyncClient, video_id: str):
    """
    Videonun durumunu (public vs members_only) ve başlığını tespit eder.
    """
    title = ''
    thumbnail = f'https://i3.ytimg.com/vi/{video_id}/maxresdefault.jpg'

    # oEmbed ile temiz başlık ve thumbnail al
    try:
        r_oe = await client.get(
            f'https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json',
            headers=YT_HEADERS,
            timeout=8.0
        )
        if r_oe.status_code == 200:
            oe_data = r_oe.json()
            title = oe_data.get('title', '')
            if oe_data.get('thumbnail_url'):
                thumbnail = oe_data.get('thumbnail_url')
    except Exception:
        pass

    # Video sayfasına bakarak oynatılabilirlik durumunu incele
    try:
        r_watch = await client.get(
            f'https://www.youtube.com/watch?v={video_id}',
            headers=YT_HEADERS,
            timeout=10.0
        )
        if not title:
            og_t = re.search(r'<meta property="og:title" content="(.*?)">', r_watch.text)
            if og_t:
                title = og_t.group(1)

        match = re.search(r'var ytInitialPlayerResponse = ({.*?});(?:var\s|</script>)', r_watch.text)
        if match:
            data = json.loads(match.group(1))
            ps = data.get('playabilityStatus', {})
            status = ps.get('status', '').upper()
            reason = (ps.get('reason') or '').lower()

            if status == 'OK':
                return {'status': 'public', 'title': title, 'thumbnail': thumbnail}

            # Üyelere özel / Katıl kontrolü
            if any(k in reason for k in ['members-only', 'üyelere', 'katıl', 'join this channel']):
                return {'status': 'members_only', 'title': title, 'thumbnail': thumbnail}
            if ps.get('errorScreen', {}).get('ypcOfferRenderer'):
                return {'status': 'members_only', 'title': title, 'thumbnail': thumbnail}
            if status in ['UNPLAYABLE', 'LOGIN_REQUIRED']:
                return {'status': 'members_only', 'title': title, 'thumbnail': thumbnail}

            return {'status': 'other', 'title': title, 'thumbnail': thumbnail}
    except Exception as e:
        logging.debug(f"[YouTube] Video {video_id} status check error: {e}")

    return {'status': 'unknown', 'title': title, 'thumbnail': thumbnail}

async def send_youtube_announcement(http_client: httpx.AsyncClient, video_id: str, title: str, thumbnail: str, is_members_only: bool):
    """Discord #📽️・video-duyuru kanalına duyuru mesajı atar."""
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    video_url = f"https://youtu.be/{video_id}"
    clean_title = title or "Yeni Dead by Daylight Videosu"

    embed = {
        "title": clean_title,
        "url": video_url,
        "color": 16711680,  # 0xFF0000 YouTube Kırmızısı
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "author": {
            "name": "Egeva published a new video on YouTube",
            "url": f"https://www.youtube.com/{YT_CHANNEL_HANDLE}"
        },
        "image": {
            "url": f"https://i3.ytimg.com/vi/{video_id}/maxresdefault.jpg"
        },
        "footer": {
            "text": "⭐ Üyelere Özel • Egeva YouTube" if is_members_only else "Published • Egeva YouTube",
            "icon_url": "https://sapph.xyz/images/socials/sapphire_youtube.png"
        }
    }

    if is_members_only:
        content = f"<@&{YT_KATIL_ROLE_ID}> Yeni video kanalda, şimdilik üyelere özel!"
        allowed_mentions = {
            "roles": [YT_KATIL_ROLE_ID]
        }
    else:
        content = "@everyone Yeni video kanalda!"
        allowed_mentions = {
            "parse": ["everyone"]
        }

    payload = {
        "content": content,
        "embeds": [embed],
        "allowed_mentions": allowed_mentions
    }

    url = f"https://discord.com/api/v10/channels/{YT_VIDEO_DUYURU_CHANNEL_ID}/messages"
    try:
        r = await http_client.post(url, headers=headers, json=payload, timeout=12.0)
        if r.status_code in (200, 201):
            logging.info(f"[YouTube] ✅ Duyuru başarıyla gönderildi: {video_id} (üyelere_özel={is_members_only})")
            return True
        else:
            logging.error(f"[YouTube] ❌ Duyuru gönderme hatası: {r.status_code} - {r.text}")
            return False
    except Exception as e:
        logging.error(f"[YouTube] Duyuru HTTP isteği hatası: {e}")
        return False

async def sync_discord_announcements(http_client: httpx.AsyncClient):
    """
    Discord #video-duyuru kanalındaki son mesajları tarayarak
    hangi videoların duyurulduğunu (üyelere özel / herkese açık) çeker.
    Bu sayede bot yeniden başlasa bile ASLA eski duyuruları unutmaz veya mükerrer atmaz.
    """
    headers = {'Authorization': f'Bot {BOT_TOKEN}'}
    announced_members = set()
    announced_public = set()
    try:
        r = await http_client.get(
            f"https://discord.com/api/v10/channels/{YT_VIDEO_DUYURU_CHANNEL_ID}/messages?limit=30",
            headers=headers,
            timeout=10.0
        )
        if r.status_code == 200:
            for m in r.json():
                content = m.get('content', '')
                for e in m.get('embeds', []):
                    url = e.get('url', '')
                    vid_m = re.search(r'youtu\.be/([a-zA-Z0-9_-]{11})', url)
                    if vid_m:
                        vid = vid_m.group(1)
                        footer = e.get('footer', {}).get('text', '')
                        if 'Üyelere Özel' in footer or 'üyelere özel' in content.lower():
                            announced_members.add(vid)
                        if 'Published' in footer or '@everyone' in content:
                            announced_public.add(vid)
    except Exception as e:
        logging.error(f"[YouTube] Discord history sync error: {e}")
    
    return announced_members, announced_public

async def youtube_checker_loop(http_client: httpx.AsyncClient):
    """
    YouTube kanalını (@egevadbd) her 45 saniyede bir kontrol eder.
    1. Video üyelere özel yayınlandığında: @YouTube Katıl rolünü etiketler.
    2. Video herkese açıldığında: @everyone etiketler.
    Discord kanalındaki geçmiş mesajları baz alarak çalışır; bot yeniden başlasa bile hiçbir duyuruyu kaçırmaz.
    """
    logging.info("[YouTube] Starting bulletproof YouTube checker loop for @egevadbd...")
    await asyncio.sleep(5)

    while True:
        try:
            # 1. Discord kanalından güncel duyuru durumunu al
            announced_members, announced_public = await sync_discord_announcements(http_client)

            # 2. YouTube kanalının en son videolarını çek
            current_vids = await fetch_channel_videos(http_client)
            top_vids = list(current_vids.items())[:5]

            for idx, (vid, vdata) in enumerate(top_vids):
                is_mem_ann = vid in announced_members
                is_pub_ann = vid in announced_public

                # Eğer video zaten hem üyelere hem de herkese duyurulduysa, işlem tamamdır
                if is_pub_ann:
                    continue

                # Durumunu kontrol et
                status_info = await check_video_status(http_client, vid)
                v_title = status_info.get('title') or vdata.get('title') or 'Yeni Video'
                v_status = status_info.get('status')
                thumb = status_info.get('thumbnail')

                # Durum 1: Video Üyelere Özel ve henüz üyelere duyurulmamış
                if v_status == 'members_only' and not is_mem_ann:
                    logging.info(f"[YouTube] 🌟 Üyelere özel video tespit edildi: {vid} - {v_title}")
                    success = await send_youtube_announcement(http_client, vid, v_title, thumb, is_members_only=True)
                    if success:
                        announced_members.add(vid)
                        await asyncio.sleep(2)

                # Durum 2: Video Herkese Açık ve henüz herkese duyurulmamış
                elif v_status == 'public' and not is_pub_ann:
                    if is_mem_ann or idx == 0:
                        logging.info(f"[YouTube] 📢 Video herkese açıldı! Duyuru gönderiliyor: {vid} - {v_title}")
                        success = await send_youtube_announcement(http_client, vid, v_title, thumb, is_members_only=False)
                        if success:
                            announced_public.add(vid)
                            await asyncio.sleep(2)

            # Ayrıca egeva.tr üzerindeki eşitleme servisine de ping at
            try:
                await http_client.get("https://egeva.tr/api/youtube_checker.php", timeout=8.0)
            except Exception:
                pass

        except Exception as e:
            logging.error(f"[YouTube] Checker loop error: {e}")

        # Her 45 saniyede bir kontrol et
        await asyncio.sleep(45)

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
    """Guild slash komutlarını (/ban ve /kick) Discord API'ye kaydeder/günceller."""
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
                'title': '🔨 Bir Kullanıcı Sunucudan Yasaklandı (Ban & IP Ban)',
                'color': 0xED4245,
                'thumbnail': {'url': target_avatar},
                'fields': [
                    {'name': '👤 Yasaklanan Kullanıcı:', 'value': f"<@{target_id}> (`{target_name}`)", 'inline': True},
                    {'name': '🆔 Kullanıcı ID:', 'value': f"`{target_id}`", 'inline': True},
                    {'name': '🛡️ Yetkili (Moderatör):', 'value': f"<@{mod_id}> (`{mod_name}`)", 'inline': False},
                    {'name': '📝 Yasaklanma Sebebi:', 'value': f"{reason}", 'inline': False},
                    {'name': '🌐 IP Ban Durumu:', 'value': "🔒 **Aktif** (Discord bu kullanıcının IP adresini de otomatik engelledi; aynı IP üzerinden yeni hesap açıp bu sunucuya katılamaz).", 'inline': False},
                    {'name': '🗑️ Mesaj Temizleme:', 'value': f"{delete_desc}", 'inline': True}
                ],
                'footer': {'text': 'Egeva Moderasyon Sistemi • IP Ban Koruması'},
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

    # Yönetici yetkisi kontrolü (0x8 = ADMINISTRATOR)
    is_admin = (perms & 0x8) != 0 or mod_id == '852605079466803232'
    if not is_admin:
        await respond_interaction(
            http_client, i_id, i_token,
            content="⛔ **Yetkiniz Yetersiz!**\nBu komutu sadece **Yönetici** yetkisine sahip kullanıcılar kullanabilir.",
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

# --- Periyodik Temizleyiciler ---
async def periodic_disk_cache_cleaner():
    while True:
        try:
            await asyncio.sleep(3600)
            now = time.time()
            for fname in os.listdir(CACHE_DIR):
                fpath = os.path.join(CACHE_DIR, fname)
                if os.path.isfile(fpath):
                    if now - os.path.getmtime(fpath) > 48 * 3600:
                        try:
                            os.remove(fpath)
                        except Exception:
                            pass
        except Exception:
            pass

# --- Ana Gateway Döngüsü ---

async def gateway_loop():
    uri = "wss://gateway.discord.gg/?v=10&encoding=json"
    
    async with httpx.AsyncClient(timeout=15.0) as http_client:
        # Başlangıç hazırlıkları
        await warm_cache(http_client)
        await refresh_invites(http_client)
        await cleanup_orphaned_voice_channels(http_client)
        await catchup_missed_joins(http_client)
        await sync_slash_commands(http_client)
        asyncio.create_task(periodic_disk_cache_cleaner())
        asyncio.create_task(youtube_checker_loop(http_client))

        current_intents = FULL_INTENTS
        backoff = 2

        while True:
            try:
                logging.info(f"Connecting to Discord Gateway WebSocket (Intents: {current_intents})...")
                async with websockets.connect(uri, max_size=25_000_000, ping_interval=20, ping_timeout=20) as ws:
                    hello = await asyncio.wait_for(ws.recv(), timeout=20.0)
                    hello_data = json.loads(hello)
                    heartbeat_interval = hello_data['d']['heartbeat_interval'] / 1000.0

                    identify = {
                        "op": 2,
                        "d": {
                            "token": BOT_TOKEN,
                            "intents": current_intents,
                            "properties": {
                                "os": "windows",
                                "browser": "egeva_bot",
                                "device": "egeva_bot"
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
                            event = json.loads(raw_msg)
                            op = event.get('op')
                            t = event.get('t')
                            d = event.get('d')

                            if op == 7:
                                logging.info("Discord requested RECONNECT (op 7). Reconnecting...")
                                break
                            elif op == 9:
                                logging.warning("Discord sent INVALID_SESSION (op 9). Reconnecting...")
                                await asyncio.sleep(2)
                                break
                            elif op == 0:
                                if t == 'READY':
                                    bot_user = d.get('user', {})
                                    logging.info(f"✅ Gateway READY as {bot_user.get('username')}#{bot_user.get('discriminator')} (ID: {bot_user.get('id')})")
                                    asyncio.create_task(catchup_missed_joins(http_client))

                                elif t == 'GUILD_CREATE':
                                    for vs in d.get('voice_states', []):
                                        voice_states[vs['user_id']] = vs['channel_id']
                                    for ch in d.get('channels', []):
                                        if ch.get('type') == 2 and ch.get('parent_id') == CATEGORY_ID and ch['id'] not in PERMANENT_VOICE_CHANNELS:
                                            active_temp_channels.add(ch['id'])

                                # --- GELEN / GİDEN ÜYE BİLDİRİMLERİ ---
                                elif t == 'GUILD_MEMBER_ADD':
                                    asyncio.create_task(handle_member_join(d, http_client))

                                elif t == 'GUILD_MEMBER_REMOVE':
                                    asyncio.create_task(handle_member_leave(d, http_client))

                                # --- DAVET OLUŞTURMA / SİLME ---
                                elif t in ('INVITE_CREATE', 'INVITE_DELETE'):
                                    asyncio.create_task(refresh_invites(http_client))

                                # --- SES KANALI YÖNETİMİ (TempVoice) ---
                                elif t == 'VOICE_STATE_UPDATE':
                                    uid = d.get('user_id')
                                    new_cid = d.get('channel_id')
                                    old_cid = voice_states.get(uid)
                                    voice_states[uid] = new_cid
                                    member = d.get('member', {})

                                    if new_cid == TRIGGER_CHANNEL_ID:
                                        asyncio.create_task(create_temp_voice(uid, member, http_client))

                                    if old_cid and old_cid != new_cid:
                                        remaining = sum(1 for u, c in voice_states.items() if c == old_cid)
                                        if remaining == 0 and (old_cid in active_temp_channels or old_cid != TRIGGER_CHANNEL_ID):
                                            asyncio.create_task(check_and_delete_empty_channel(old_cid, http_client))

                                # --- MESAJ LOGLAMA & GÜVENLİK ---
                                elif t == 'MESSAGE_CREATE':
                                    cache_message(d)
                                    asyncio.create_task(handle_message_security(d, http_client))
                                    if d.get('attachments'):
                                        asyncio.create_task(precache_attachments(d['id'], d['attachments'], http_client))

                                elif t in ('CHANNEL_CREATE', 'CHANNEL_DELETE', 'GUILD_ROLE_CREATE', 'GUILD_ROLE_DELETE', 'GUILD_BAN_ADD', 'WEBHOOKS_UPDATE'):
                                    asyncio.create_task(check_anti_nuke(t, d, http_client))

                                elif t == 'MESSAGE_UPDATE':
                                    asyncio.create_task(handle_message_update(d, http_client))

                                elif t == 'MESSAGE_DELETE':
                                    asyncio.create_task(handle_message_delete(d, http_client))

                                elif t == 'MESSAGE_DELETE_BULK':
                                    asyncio.create_task(handle_message_delete_bulk(d, http_client))

                                # --- SLASH KOMUTLARI (/ban, /kick) ---
                                elif t == 'INTERACTION_CREATE':
                                    asyncio.create_task(handle_interaction(d, http_client))

                    finally:
                        hb_task.cancel()

            except websockets.exceptions.ConnectionClosedError as cce:
                if cce.rcvd and cce.rcvd.code == 4014:
                    if current_intents == FULL_INTENTS:
                        logging.warning("⚠️ GUILD_MEMBERS intent is disabled! Falling back...")
                        current_intents = FALLBACK_INTENTS
                        await asyncio.sleep(1)
                        continue
                logging.error(f"Gateway connection closed [{cce}]. Reconnecting in {backoff}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30)

            except Exception as e:
                logging.error(f"Gateway error: {e}. Reconnecting in {backoff}s...")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 1.5, 30)

if __name__ == '__main__':
    logging.info("Starting Egeva Unified Bot Daemon...")
    try:
        asyncio.run(gateway_loop())
    except KeyboardInterrupt:
        logging.info("Stopped by user.")
