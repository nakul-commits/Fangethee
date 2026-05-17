#!/usr/bin/env python3
"""
FANGETHEE v1.0 — Backend Server
8 Anti-Piracy Technologies. Real APIs. Zero Simulations.
Domain: fangethee.edgeone.dev
"""

import os
import re
import time
import socket
import ipaddress
from functools import wraps
from collections import defaultdict

import requests
import whois
import mmh3
import codecs
import dns.resolver
from bs4 import BeautifulSoup, Comment
from flask import Flask, request, jsonify
from flask_cors import CORS

# ── CONFIGURATION ────────────────────────────────────────────────────────

BREVO_API_KEY = os.environ.get('BREVO_API_KEY', '')
FANGETHEE_EMAIL = os.environ.get('FANGETHEE_EMAIL', 'nakuldivyanakul@gmail.com')

CLOUDFLARE_IPS = set()

def load_cloudflare_ips():
    global CLOUDFLARE_IPS
    try:
        for url in ['https://www.cloudflare.com/ips-v4', 'https://www.cloudflare.com/ips-v6']:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                for cidr in resp.text.strip().split('\n'):
                    cidr = cidr.strip()
                    if cidr:
                        CLOUDFLARE_IPS.add(ipaddress.ip_network(cidr))
    except Exception as e:
        print(f"[!] Cloudflare IP load failed: {e}")

load_cloudflare_ips()

# ── FLASK APP ────────────────────────────────────────────────────────────

app = Flask(__name__)
CORS(app, origins=[
    'http://localhost:5000', 'http://127.0.0.1:5000',
    'http://localhost:8000', 'http://127.0.0.1:8000',
    'https://fangethee.edgeone.dev', 'null'
])

# ── RATE LIMITER ─────────────────────────────────────────────────────────

rate_cache = defaultdict(list)

def rate_limit(max_requests=5, window_seconds=60):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            ip = request.remote_addr or '127.0.0.1'
            now = time.time()
            rate_cache[ip] = [t for t in rate_cache[ip] if now - t < window_seconds]
            if len(rate_cache[ip]) >= max_requests:
                return jsonify({"error": "Rate limit. Slow down.", "retry_in": window_seconds}), 429
            rate_cache[ip].append(now)
            return f(*args, **kwargs)
        return wrapper
    return decorator

# ── SANITIZER ────────────────────────────────────────────────────────────

def sanitize(raw):
    raw = re.sub(r'[^a-zA-Z0-9\s\-\.]', '', raw or '')
    raw = raw.strip()[:100]
    if not raw:
        raise ValueError("Empty query")
    return raw

# ── HELPERS ──────────────────────────────────────────────────────────────

def is_cloudflare_ip(ip_str):
    try:
        ip = ipaddress.ip_address(ip_str)
        for net in CLOUDFLARE_IPS:
            if ip in net:
                return True
    except:
        pass
    return False

def resolve_ip(domain):
    try:
        return socket.gethostbyname(domain)
    except:
        return None

def get_nameservers(domain):
    try:
        answers = dns.resolver.resolve(domain, 'NS')
        return [str(ns).lower().rstrip('.') for ns in answers]
    except:
        return []

# ── TECH 1: CRT.SH ───────────────────────────────────────────────────────

def hunt_crtsh(query, limit=15):
    try:
        r = requests.get(f"https://crt.sh/?q=%25{query}%25&output=json", timeout=25)
        if r.status_code != 200:
            return []
        domains = set()
        for entry in r.json():
            for d in entry.get('name_value', '').split('\n'):
                d = d.strip().lower()
                if d and '*' not in d and len(d) < 100:
                    domains.add(d)
        return sorted(domains)[:limit]
    except:
        return []

# ── TECH 17: FAVICON HASH ────────────────────────────────────────────────

def favicon_hash(domain):
    for scheme in ['https', 'http']:
        try:
            r = requests.get(f"{scheme}://{domain}/favicon.ico", timeout=6, allow_redirects=True)
            if r.status_code == 200 and len(r.content) > 100:
                return mmh3.hash(codecs.encode(r.content, 'base64'))
        except:
            continue
    return None

# ── TECH 7a: WHOIS ABUSE CONTACTS ────────────────────────────────────────

def get_abuse_contacts(domain):
    emails = set()
    try:
        w = whois.whois(domain)
        for field in ['abuse_contact_email', 'registrar_abuse_contact_email',
                      'tech_email', 'admin_email', 'email', 'emails']:
            val = w.get(field)
            if val:
                if isinstance(val, list):
                    for e in val:
                        if '@' in str(e):
                            emails.add(str(e).strip().lower())
                elif '@' in str(val):
                    emails.add(str(val).strip().lower())
    except:
        pass
    return list(emails)

# ── TECH 7b: SEND EMAIL VIA BREVO ────────────────────────────────────────

def send_takedown_email(to_email, domain, reason="pirated content"):
    if not BREVO_API_KEY:
        print(f"[!] No BREVO key. Skipping email to {to_email}")
        return False
    try:
        from sib_api_v3_sdk import ApiClient, TransactionalEmailsApi, SendSmtpEmail
        config = ApiClient()
        config.api_key['api-key'] = BREVO_API_KEY
        api = TransactionalEmailsApi(ApiClient(config))
        email = SendSmtpEmail(
            sender={"email": FANGETHEE_EMAIL, "name": "Fangethee"},
            to=[{"email": to_email}],
            subject=f"DMCA Takedown — {domain}",
            html_content=f"<h2>DMCA Takedown</h2><p><b>Domain:</b> {domain}</p><p><b>Reason:</b> {reason}</p><p>Immediate removal requested.</p>"
        )
        api.send_transac_email(email)
        return True
    except Exception as e:
        print(f"[!] Email failed: {e}")
        return False

# ── TECH 4: REVERSE IP ───────────────────────────────────────────────────

def reverse_ip_scan(ip):
    try:
        r = requests.get(f"https://api.hackertarget.com/reverseiplookup/?q={ip}", timeout=15)
        if r.status_code != 200:
            return []
        return [line.strip().lower() for line in r.text.split('\n') if line.strip() and 'error' not in line.lower()][:50]
    except:
        return []

# ── TECH 20: HTML COMMENTS ───────────────────────────────────────────────

def extract_comments(domain):
    comments = []
    for scheme in ['https', 'http']:
        try:
            r = requests.get(f"{scheme}://{domain}/", timeout=10, headers={'User-Agent': 'Mozilla/5.0'})
            if r.status_code in [200, 403, 404]:
                soup = BeautifulSoup(r.text, 'html.parser')
                found = soup.find_all(string=lambda t: isinstance(t, Comment))
                comments = [c.strip() for c in found if c.strip() and len(c.strip()) > 5]
                if comments:
                    break
        except:
            continue
    return comments[:20]

# ── TECH 22: HEADER FINGERPRINT ──────────────────────────────────────────

def fingerprint_headers(domain):
    info = {'server': '', 'x_powered_by': '', 'cors': '', 'content_type': '', 'cf_ray': '', 'cf_cache': ''}
    for scheme in ['https', 'http']:
        try:
            r = requests.head(f"{scheme}://{domain}/", timeout=6, allow_redirects=True)
            info['server'] = r.headers.get('Server', '')
            info['x_powered_by'] = r.headers.get('X-Powered-By', '')
            info['cors'] = r.headers.get('Access-Control-Allow-Origin', '')
            info['content_type'] = r.headers.get('Content-Type', '')
            info['cf_ray'] = r.headers.get('CF-Ray', '')
            info['cf_cache'] = r.headers.get('CF-Cache-Status', '')
            break
        except:
            continue
    return info

# ── TECH 12: PLATFORM SCANNER ────────────────────────────────────────────

def search_platforms(query):
    results = {'github': [], 'reddit': []}
    try:
        gh = requests.get(f"https://api.github.com/search/code?q={query}+magnet+OR+torrent", timeout=10,
                          headers={'Accept': 'application/vnd.github.v3+json'})
        if gh.status_code == 200:
            results['github'] = [item['html_url'] for item in gh.json().get('items', [])[:5]]
    except:
        pass
    try:
        rd = requests.get(f"https://www.reddit.com/search.json?q={query}+stream+OR+download&limit=5", timeout=10,
                          headers={'User-Agent': 'Fangethee/1.0'})
        if rd.status_code == 200:
            results['reddit'] = [f"https://reddit.com{post['data']['permalink']}" for post in rd.json().get('data', {}).get('children', [])]
    except:
        pass
    return results

# ── INFRASTRUCTURE ANALYSIS ──────────────────────────────────────────────

def analyze_infrastructure(domain):
    ip = resolve_ip(domain)
    cf = is_cloudflare_ip(ip) if ip else False
    ns = get_nameservers(domain)
    cf_ns = any('cloudflare' in n for n in ns)
    headers = fingerprint_headers(domain)
    cf_header = bool(headers.get('cf_ray') or 'cloudflare' in headers.get('server', '').lower())
    is_cf = cf or cf_ns or cf_header
    hosting = ''
    if ip and not cf:
        try:
            w = whois.whois(ip)
            hosting = w.get('org', '') or w.get('description', '') or ''
            if isinstance(hosting, list):
                hosting = hosting[0] if hosting else ''
        except:
            pass
    abuse = get_abuse_contacts(domain)
    return {
        'ip': ip or 'Unknown',
        'cloudflare': is_cf,
        'cloudflare_method': 'IP' if cf else ('NS' if cf_ns else ('Headers' if cf_header else 'None')),
        'nameservers': ns[:3],
        'hosting': hosting[:100] if hosting else 'Unknown',
        'abuse_contacts': abuse
    }

# ── TECH 8: ATTRITION ENGINE ─────────────────────────────────────────────

def calculate_attrition(domain_count, operators_linked, takedowns_sent):
    cost_per_domain = 30
    hours_per_setup = 3
    return {
        'monthly_cost_to_pirates': domain_count * cost_per_domain,
        'hours_wasted_by_pirates': domain_count * hours_per_setup,
        'our_cost': round(takedowns_sent * 0.003, 3),
        'verdict': 'UNPROFITABLE' if (domain_count * cost_per_domain) > 2000 else 'MARGINAL'
    }

# ── MAIN HUNT ROUTE ──────────────────────────────────────────────────────

@app.route('/api/hunt')
@rate_limit(max_requests=5, window_seconds=60)
def hunt():
    query = request.args.get('title', '')
    try:
        query = sanitize(query)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    start_time = time.time()
    domains = hunt_crtsh(query)

    if not domains:
        return jsonify({
            "query": query,
            "domains_found": 0,
            "operators_linked": 0,
            "takedowns_sent": 0,
            "scan_time_seconds": round(time.time() - start_time, 2),
            "results": [],
            "platform_links": search_platforms(query),
            "attrition": {"verdict": "NO TARGETS"}
        })

    results = []
    favicon_groups = defaultdict(list)
    takedowns_sent = 0
    abuse_cache = set()

    for domain in domains[:12]:
        fh = favicon_hash(domain)
        infra = analyze_infrastructure(domain)
        comments = extract_comments(domain)[:5]

        if fh:
            favicon_groups[fh].append(domain)

        if infra['abuse_contacts']:
            for email in infra['abuse_contacts']:
                if email not in abuse_cache:
                    abuse_cache.add(email)
                    if BREVO_API_KEY:
                        send_takedown_email(email, domain)
                        takedowns_sent += 1

        results.append({
            'domain': domain,
            'favicon_hash': str(fh) if fh else None,
            'cloudflare': infra['cloudflare'],
            'hosting': infra['hosting'],
            'abuse_contacts': infra['abuse_contacts'],
            'comments_found': len(comments),
            'sample_comment': comments[0] if comments else None,
            'server_header': infra.get('server', ''),
            'ip': infra['ip']
        })

    operators_linked = len([g for g in favicon_groups.values() if len(g) > 1])
    attrition = calculate_attrition(len(results), operators_linked, takedowns_sent)

    return jsonify({
        "query": query,
        "domains_found": len(results),
        "operators_linked": operators_linked,
        "takedowns_sent": takedowns_sent,
        "scan_time_seconds": round(time.time() - start_time, 2),
        "results": results,
        "platform_links": search_platforms(query),
        "attrition": attrition
    })

# ── SEND TAKEDOWNS ROUTE (MANUAL TRIGGER) ────────────────────────────────

@app.route('/api/takedown', methods=['POST'])
@rate_limit(max_requests=3, window_seconds=120)
def manual_takedown():
    data = request.get_json(force=True) or {}
    domain = data.get('domain', '')
    email = data.get('email', '')

    if not domain or not email:
        return jsonify({"error": "domain and email required"}), 400

    success = send_takedown_email(email, domain)
    return jsonify({"domain": domain, "email": email, "sent": success})

# ── HEALTH CHECK ─────────────────────────────────────────────────────────

@app.route('/api/health')
def health():
    return jsonify({
        "status": "ONLINE",
        "version": "1.0",
        "technologies": 8,
        "brevo_configured": bool(BREVO_API_KEY),
        "cloudflare_ips_loaded": len(CLOUDFLARE_IPS) > 0,
        "timestamp": time.time()
    })

# ── RUN ──────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    print("""
    ╔═══════════════════════════════════════════╗
    ║   FANGETHEE v1.0 — Backend Server        ║
    ║   8 Technologies Active                  ║
    ║   Domain: fangethee.edgeone.dev          ║
    ╚═══════════════════════════════════════════╝
    """)
    app.run(host='0.0.0.0', port=5000, debug=False)