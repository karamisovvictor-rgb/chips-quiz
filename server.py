#!/usr/bin/env python3
"""Chips Quiz — serveur HTTP local. Python 3.9+, sans installation de paquets."""
import argparse
import base64
import binascii
import hmac
import copy
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import unicodedata
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'vendor'))
import qrcode

LOCK = threading.RLock()
STATE_FILE = ROOT / 'partie.json'
PORT = 8765
PUBLIC_URL = (os.environ.get('PUBLIC_URL') or os.environ.get('RENDER_EXTERNAL_URL') or '').rstrip('/')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', '')
ADMIN_USER = 'admin'


def norm(value):
    value = unicodedata.normalize('NFKD', value.casefold())
    value = ''.join(c for c in value if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[^\W_]+', value, re.UNICODE))

def distance(a,b):
    # Optimal string alignment: insertions, deletions, substitutions and adjacent swaps.
    d=[[i+j if i==0 or j==0 else 0 for j in range(len(b)+1)] for i in range(len(a)+1)]
    for i in range(1,len(a)+1):
        for j in range(1,len(b)+1):
            d[i][j]=min(d[i-1][j]+1,d[i][j-1]+1,d[i-1][j-1]+(a[i-1]!=b[j-1]))
            if i>1 and j>1 and a[i-1]==b[j-2] and a[i-2]==b[j-1]:
                d[i][j]=min(d[i][j],d[i-2][j-2]+1)
    return d[-1][-1]

def grade(texts,tastes):
    variants=[{norm(x) for x in [t['flavor']]+t['aliases'] if norm(x)} for t in tastes]
    entries=[{'text':x,'target':None,'status':'empty' if not norm(x) else 'wrong'} for x in texts]
    used=set()
    # Reserve exact matches before considering spelling variants.
    for i,x in enumerate(texts):
        n=norm(x)
        if not n: continue
        hits=[j for j,v in enumerate(variants) if n in v]
        if len(hits)==1:
            j=hits[0]
            if j not in used: entries[i].update(target=j,status='exact'); used.add(j)
            else: entries[i]['status']='duplicate'
        elif len(hits)>1: entries[i]['status']='review'
    for i,x in enumerate(texts):
        if entries[i]['status']!='wrong': continue
        n=norm(x)
        distances=[min((distance(n,v) for v in group),default=1000) for group in variants]
        best=min(distances,default=1000)
        hits=[j for j,d in enumerate(distances) if d==best]
        # Very short words are never auto-corrected. A unique close variant may score.
        if len(n)>=5 and best==1 and len(hits)==1 and hits[0] not in used:
            j=hits[0]; entries[i].update(target=j,status='spelling'); used.add(j)
        elif best<=2 or (len(n)>=8 and best/len(n)<=0.30):
            entries[i]['status']='review'
    return entries

def points(a):
    if 'entries' in a:
        return len({x['target'] for x in a['entries'] if x.get('target') is not None})
    return int(a.get('correct',False))

def migrate(data):
    for r in data['rounds']:
        if 'tastes' not in r:
            r['tastes']=[{'flavor':r.pop('flavor',''),'aliases':r.pop('aliases',[])}]
    for player in data['players'].values():
        for key,a in player['answers'].items():
            if 'entries' not in a:
                a['entries']=[{'text':a.get('text',''),'target':0 if a.get('correct') else None,'status':'exact' if a.get('correct') else 'wrong'}]
    return data

def fresh(rounds=None):
    return {'game': secrets.token_hex(8), 'phase':'lobby', 'round': -1,
            'rounds': rounds or [{'tastes':[{'flavor':'','aliases':[]}]} for _ in range(5)], 'players':{}}

def load():
    try:
        data = json.loads(STATE_FILE.read_text(encoding='utf-8'))
        if data.get('phase') in ('lobby','open','review','reveal','finished') and isinstance(data['players'],dict) and isinstance(data['rounds'],list) and data['rounds']:
            return migrate(data)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return fresh()

STATE = load()

def save():
    temp = STATE_FILE.with_suffix('.tmp')
    temp.write_text(json.dumps(STATE, ensure_ascii=False, indent=2),encoding='utf-8')
    os.replace(temp,STATE_FILE)

def network_urls():
    if PUBLIC_URL: return [PUBLIC_URL + '/joueur']
    ips=[]
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1',80))
            ips.append(s.getsockname()[0])
    except OSError: pass
    try:
        ips.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError: pass
    valid=[]
    for ip in ips:
        try:
            a=ipaddress.ip_address(ip)
            if not (a.is_loopback or a.is_link_local or a.is_unspecified) and ip not in valid: valid.append(ip)
        except ValueError: pass
    return [f'http://{ip}:{PORT}/joueur' for ip in valid] or [f'http://127.0.0.1:{PORT}/joueur']

def current_answer(p):
    return p['answers'].get(str(STATE['round']),{})

def published_count():
    return STATE['round'] + (1 if STATE['phase'] in ('reveal','finished') else 0)

def score(p):
    return sum(points(a) for r,a in p['answers'].items() if int(r)<published_count())

def board():
    ordered=sorted(STATE['players'].values(),key=lambda p:(-score(p),p['name'].casefold()))
    results=[]; prev=None; rank=0
    for i,p in enumerate(ordered,1):
        s=score(p)
        if s!=prev: rank=i
        results.append({'name':p['name'],'score':s,'rank':rank}); prev=s
    return results

def view(role, token=''):
    phase=STATE['phase']; idx=STATE['round']; players=STATE['players']
    tastes=STATE['rounds'][idx]['tastes'] if idx>=0 else []
    out={'game':STATE['game'],'phase':phase,'round':idx+1,'total':len(STATE['rounds']),
         'taste_count':len(tastes),'max_points':sum(len(r['tastes']) for r in STATE['rounds']),
         'count':len(players),'answered':sum(bool(current_answer(p)) for p in players.values()),
         'board':board(),'join_urls':network_urls()}
    out['join_url']=STATE.get('join_url') if STATE.get('join_url') in out['join_urls'] else out['join_urls'][0]
    if phase in ('reveal','finished') and idx>=0:
        out['flavors']=[t['flavor'] for t in tastes]
        out['flavor']=' et '.join(out['flavors'])
    if role=='admin':
        out['rounds']=copy.deepcopy(STATE['rounds'])
        out['players']=[{'id':k,'name':p['name'],'score':score(p),'submitted':bool(current_answer(p)),
                         'entries':copy.deepcopy(current_answer(p).get('entries',[])),
                         'round_points':points(current_answer(p))} for k,p in players.items()]
        out['pending']=sum(x['status']=='review' for p in out['players'] for x in p['entries'])
    if role=='player':
        p=players.get(token)
        a=current_answer(p) if p else {}
        out['me']=None if p is None else {'name':p['name'],'score':score(p),'submitted':bool(a),
                     'answers':[x['text'] for x in a.get('entries',[])]}
        if p is not None and phase in ('reveal','finished'):
            out['me']['round_points']=points(a)
            out['me']['results']=[{'text':x['text'],'correct':x.get('target') is not None} for x in a.get('entries',[])]
    return out

class BadRequest(Exception): pass

def require(test,msg):
    if not test: raise BadRequest(msg)

def player_action(action,data):
    phase=STATE['phase']
    if action=='join':
        require(phase!='finished','La partie est terminée.')
        name=str(data.get('name','')).strip()
        require(1<=len(name)<=24 and bool(norm(name)), 'Choisis un pseudo de 1 à 24 caractères.')
        require(len(STATE['players'])<200,'La partie est complète.')
        require(not any(norm(p['name'])==norm(name) for p in STATE['players'].values()),'Ce pseudo est déjà utilisé.')
        token=secrets.token_urlsafe(24)
        STATE['players'][token]={'name':name,'answers':{}}
        return {'token':token, 'state':view('player',token)}
    if action=='answer':
        token=str(data.get('token','')); p=STATE['players'].get(token)
        require(p is not None,'Rejoins la partie à nouveau.')
        require(phase=='open','Les réponses sont fermées.')
        require(data.get('round')==STATE['round']+1,'Cette manche a changé. Réessaie.')
        tastes=STATE['rounds'][STATE['round']]['tastes']
        raw=data.get('answers')
        require(isinstance(raw,list) and len(raw)==len(tastes),'Nombre de réponses incorrect.')
        require(all(isinstance(x,str) and len(x)<=100 for x in raw),'Chaque réponse doit contenir au maximum 100 caractères.')
        texts=[x.strip() for x in raw]
        require(any(norm(x) for x in texts),'Entre au moins une réponse.')
        previous=current_answer(p)
        if not previous or [x['text'] for x in previous['entries']]!=texts:
            p['answers'][str(STATE['round'])]={'entries':grade(texts,tastes)}
        return {'state':view('player',token)}
    raise BadRequest('Action inconnue.')

def admin_action(action,data):
    phase=STATE['phase']
    if action=='network':
        require(data.get('url') in network_urls(),'Adresse réseau inconnue.')
        STATE['join_url']=data['url']
    elif action=='configure':
        require(phase=='lobby','La configuration est verrouillée après le début.')
        raw=data.get('rounds'); require(isinstance(raw,list) and 1<=len(raw)<=30,'Prévois 1 à 30 manches.')
        rounds=[]
        for r in raw:
            require(isinstance(r,dict),'Manche invalide.')
            tastes=r.get('tastes')
            require(isinstance(tastes,list) and 1<=len(tastes)<=10,'Prévois 1 à 10 goûts par chips.')
            parsed=[]
            for t in tastes:
                require(isinstance(t,dict),'Goût invalide.')
                flavor=str(t.get('flavor','')).strip()
                require(len(flavor)<=100,'Goût trop long.')
                aliases=t.get('aliases',[])
                require(isinstance(aliases,list) and len(aliases)<=30,'30 synonymes maximum par goût.')
                parsed.append({'flavor':flavor,'aliases':[str(a).strip()[:100] for a in aliases if str(a).strip()]})
            rounds.append({'tastes':parsed})
        STATE['rounds']=rounds
    elif action=='start':
        require(phase=='lobby','La partie est déjà lancée.')
        require(all(norm(t['flavor']) for r in STATE['rounds'] for t in r['tastes']),'Renseigne tous les goûts avant de commencer.')
        for r in STATE['rounds']:
            names=[norm(t['flavor']) for t in r['tastes']]
            require(len(set(names))==len(names),'Deux goûts identiques dans une même manche.')
        require(bool(STATE['players']),'Attends au moins un joueur.')
        STATE['round']=0; STATE['phase']='open'
    elif action=='close':
        require(phase=='open','La manche n’est pas ouverte.')
        STATE['phase']='review'
    elif action=='judge':
        require(phase in ('open','review'),'La correction est possible avant la révélation.')
        p=STATE['players'].get(str(data.get('id',''))); require(p is not None,'Joueur inconnu.')
        entries=current_answer(p).get('entries',[])
        i=data.get('index'); target=data.get('target')
        require(type(i) is int and 0<=i<len(entries) and bool(norm(entries[i]['text'])),'Réponse invalide.')
        require(data.get('text')==entries[i]['text'] and data.get('round')==STATE['round']+1,'La réponse ou la manche a changé. Vérifie à nouveau.')
        require(target is None or (type(target) is int and 0<=target<len(STATE['rounds'][STATE['round']]['tastes'])),'Goût invalide.')
        require(target is None or not any(j!=i and x.get('target')==target for j,x in enumerate(entries)),'Ce goût est déjà crédité pour ce joueur. Corrige d’abord l’autre réponse.')
        entries[i].update(target=target,status='manual' if target is not None else 'rejected')
    elif action=='reveal':
        require(phase=='review','Clôture et corrige la manche avant de révéler.')
        require(not any(x['status']=='review' for p in STATE['players'].values() for x in current_answer(p).get('entries',[])),'Décide d’abord des réponses à vérifier.')
        STATE['phase']='reveal'
    elif action=='next':
        require(phase=='reveal','Révèle le résultat avant de continuer.')
        if STATE['round']+1>=len(STATE['rounds']): STATE['phase']='finished'
        else: STATE['round']+=1; STATE['phase']='open'
    elif action=='remove':
        require(phase=='lobby','Le retrait est uniquement possible avant le début.')
        STATE['players'].pop(str(data.get('id','')),None)
    elif action=='reset':
        rounds=copy.deepcopy(STATE['rounds']); url=STATE.get('join_url'); STATE.clear(); STATE.update(fresh(rounds)); STATE['join_url']=url
    else: raise BadRequest('Action inconnue.')
    return {'state':view('admin')}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,format,*args): pass
    def log_request(self, code='-', size='-'):
        path=urlparse(self.path).path
        if path in ('/organisateur','/api/admin') and (path=='/organisateur' or str(code)!='200' or self.command=='POST'):
            print(f'Organisateur: {self.command} {path} -> {code}', flush=True)
    def admin_ok(self):
        if not ADMIN_PASSWORD: return False
        auth=self.headers.get('Authorization','')
        if not auth.startswith('Basic '): return False
        try:
            raw=base64.b64decode(auth[6:],validate=True).decode('utf-8')
        except (ValueError, UnicodeError, binascii.Error): return False
        return hmac.compare_digest(raw.encode(), (ADMIN_USER+':'+ADMIN_PASSWORD).encode())
    def challenge(self):
        self.send_response(401)
        self.send_header('WWW-Authenticate','Basic realm="Chips Quiz", charset="UTF-8"')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length','0')
        self.end_headers()
    def send_data(self,data,content_type='application/json; charset=utf-8',status=200):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode('utf-8')
        self.send_response(status); self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer')
        self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        u=urlparse(self.path); path=u.path; q=parse_qs(u.query)
        if path == '/':
            self.send_response(302); self.send_header('Location','/joueur'); self.send_header('Content-Length','0'); self.end_headers(); return
        if path=='/health': self.send_data({'ok':True}); return
        if path=='/organisateur/':
            self.send_response(302); self.send_header('Location','/organisateur'); self.send_header('Content-Length','0'); self.end_headers(); return
        if path in ('/organisateur','/joueur','/projection'):
            self.send_data((ROOT/'web'/'index.html').read_bytes(),'text/html; charset=utf-8'); return
        if path in ('/app.js','/style.css'):
            self.send_data((ROOT/'web'/path[1:]).read_bytes(),'text/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8'); return
        if path in ('/api/admin','/api/player','/api/projector'):
            role=path.split('/')[-1]
            if role=='admin' and not self.admin_ok(): self.send_data({'error':'Identifiant ou mot de passe incorrect.'},status=401); return
            with LOCK: data=view(role,q.get('token',[''])[0])
            self.send_data(data); return
        if path=='/qr.svg':
            url=q.get('url',[''])[0]
            if url not in network_urls(): url=network_urls()[0]
            qr=qrcode.QRCode(border=4); qr.add_data(url); qr.make(fit=True); matrix=qr.get_matrix(); n=len(matrix)
            d=''.join(f'M{x},{y}h1v1h-1z' for y,row in enumerate(matrix) for x,v in enumerate(row) if v)
            svg=f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="white"/><path fill="black" d="{d}"/></svg>'
            self.send_data(svg.encode(),'image/svg+xml'); return
        self.send_data({'error':'Page introuvable.'},status=404)
    def do_POST(self):
        path=urlparse(self.path).path
        if path not in ('/api/admin','/api/player'):
            self.send_data({'error':'Page introuvable.'},status=404); return
        if path=='/api/admin' and not self.admin_ok(): self.send_data({'error':'Identifiant ou mot de passe incorrect.'},status=401); return
        # JSON obligatoire, et origine locale identique pour bloquer les requêtes cross-site.
        origin=self.headers.get('Origin'); host=self.headers.get('Host','')
        if origin and origin!=(PUBLIC_URL or f'http://{host}'):
            self.send_data({'error':'Origine refusée.'},status=403); return
        if not self.headers.get('Content-Type','').startswith('application/json'):
            self.send_data({'error':'Format JSON requis.'},status=415); return
        try:
            size=int(self.headers.get('Content-Length','0')); require(0<size<=2097152,'Requête trop grande.')
            data=json.loads(self.rfile.read(size)); require(isinstance(data,dict),'Requête invalide.')
            with LOCK:
                before=copy.deepcopy(STATE)
                try:
                    action=data.get('action')
                    result=(admin_action if path.endswith('admin') else player_action)(action,data)
                    save()
                except Exception:
                    STATE.clear(); STATE.update(before); raise
            self.send_data(result)
        except (BadRequest,ValueError,TypeError) as e:
            self.send_data({'error':str(e)},status=400)
        except OSError:
            self.send_data({'error':'Impossible de sauvegarder la partie. Vérifie les droits du dossier.'},status=500)

def main():
    global PORT
    parser=argparse.ArgumentParser(description='Chips Quiz'); parser.add_argument('--port',type=int,default=int(os.environ.get('PORT','8765'))); parser.add_argument('--no-browser',action='store_true'); args=parser.parse_args(); PORT=args.port
    if len(ADMIN_PASSWORD)<16: parser.error('ADMIN_PASSWORD doit contenir au moins 16 caractères.')
    if os.environ.get('RENDER') and not PUBLIC_URL.startswith('https://'): parser.error('Une URL publique HTTPS est nécessaire.')
    server=ThreadingHTTPServer(('0.0.0.0',PORT),Handler)
    print('\n  CHIPS QUIZ — serveur démarré\n',flush=True)
    print(f'  Organisateur : http://127.0.0.1:{PORT}/organisateur')
    print(f'  Projection   : http://127.0.0.1:{PORT}/projection')
    for url in network_urls(): print(f'  Joueurs      : {url}')
    print('\n  Laisse cette fenêtre ouverte pendant la partie. Ctrl+C pour arrêter.\n',flush=True)
    if not args.no_browser and not PUBLIC_URL: threading.Timer(0.5,lambda:webbrowser.open(f'http://127.0.0.1:{PORT}/organisateur')).start()
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__': main()
