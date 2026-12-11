import hashlib
import argparse, asyncio, json, re, sqlite3, subprocess, tempfile, shutil, os
from pathlib import Path
from urllib.parse import urljoin, urlparse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from difflib import SequenceMatcher
import unicodedata
from PIL import Image, ImageDraw, ImageFont, ImageOps

BASE = Path(__file__).resolve().parent
SITE = 'https://clubaindependiente.com.ar/futbol'
VOICE = 'es-AR-TomasNeural'
W,H = 1080,1920

def run(*args):
    subprocess.run([str(x) for x in args], check=True)

def fetch(url):
    import requests
    r=requests.get(url, timeout=25, headers={'User-Agent':'CAI student news project/1.0'})
    r.raise_for_status()
    r.encoding = 'utf-8'
    return r

FUENTES = [
    ("Club", SITE, r"/noticias/\d+_"),
    ("TyC Sports", "https://www.tycsports.com/independiente.html", r"/independiente/[^?]+-id\d+\.html"),
    ("Olé", "https://www.ole.com.ar/independiente", r"/[^?]+_0_[^?]+\.html"),
    ("ESPN", "https://www.espn.com.ar/futbol/equipo/_/id/11/independiente", r"/nota/_/id/\d+/"),
]
HISTORIAL = BASE / 'publicadas.json'


def normalizar(text):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKD', text.lower()).encode('ascii','ignore').decode()))


def repetida(a, b):
    if a['url'] == b['url']:
        return True
    aa, bb = normalizar(a['titulo']), normalizar(b['titulo'])
    if SequenceMatcher(None, aa, bb).ratio() >= .76:
        return True
    stop = {'independiente','rojo','para','ante','sobre','como','tras','este','esta','desde','con','del','las','los','una','por','que','futbol'}
    x = {w for w in aa.split() if len(w)>3} - stop
    y = {w for w in bb.split() if len(w)>3} - stop
    return len(x & y)>=3 and len(x & y)/max(1,min(len(x),len(y)))>=.75


def fecha_articulo(soup, url):
    for selector in ['meta[property="article:published_time"]','meta[name="date"]','meta[itemprop="datePublished"]','time[datetime]']:
        tag = soup.select_one(selector)
        if tag:
            try:
                d = datetime.fromisoformat((tag.get('content') or tag.get('datetime')).replace('Z','+00:00'))
                return d.replace(tzinfo=d.tzinfo or ZoneInfo('America/Argentina/Buenos_Aires')).astimezone(timezone.utc)
            except (ValueError, TypeError): pass
    for tag in soup.select('script[type="application/ld+json"]'):
        value = re.search(r'"datePublished"\s*:\s*"([^"]+)"',tag.get_text())
        if value:
            try:
                d=datetime.fromisoformat(value.group(1).replace('Z','+00:00'))
                return d.replace(tzinfo=d.tzinfo or ZoneInfo('America/Argentina/Buenos_Aires')).astimezone(timezone.utc)
            except ValueError: pass
    m = re.search(r'/noticias/(\d{10})_',url)
    if m: return datetime.fromtimestamp(int(m.group(1)),timezone.utc)
    return None


def noticias_web():
    from bs4 import BeautifulSoup
    from concurrent.futures import ThreadPoolExecutor
    now = datetime.now(timezone.utc)
    previous = json.loads(HISTORIAL.read_text(encoding='utf-8')) if HISTORIAL.exists() else []
    def enlaces(fuente):
        name, page, pattern = fuente
        try:
            soup=BeautifulSoup(fetch(page).text,'html.parser')
            urls=list(dict.fromkeys(urljoin(page,a['href']).split('?')[0].split('#')[0] for a in soup.select('a[href]') if re.search(pattern,a['href'])))
            return [(name,url) for url in urls[:18] if urlparse(url).hostname and urlparse(url).hostname.endswith(urlparse(page).hostname.removeprefix('www.'))]
        except Exception as e:
            print(f'{name}: {e}')
            return []
    def articulo(item):
        name,url=item
        try:
            soup=BeautifulSoup(fetch(url).text,'html.parser')
            def meta(prop):
                tag=soup.select_one(f'meta[property="{prop}"]')
                return tag.get('content','').strip() if tag else ''
            title=meta('og:title')
            heading=soup.select_one('h1' if name!='Club' else 'h2')
            if heading: title=heading.get_text(' ',strip=True)
            desc=meta('og:description')
            if not desc:
                tag=soup.select_one('meta[name="description"]')
                desc=tag.get('content','') if tag else ''
            img=meta('og:image')
            if name=='Club':
                img=next((a.get('href') or a.get('src') for a in soup.select('a[href],img[src]') if '/img/noticias/' in (a.get('href') or a.get('src') or '')),img)
            if not title or not desc or not img: return None
            if name!='Club' and not re.search(r'\bindependiente\b',title+' '+desc,re.I): return None
            if re.search(r'Independiente Rivadavia|Independiente del Valle|Independiente Medell[ií]n|Independiente Santa Fe',title,re.I) and not re.search(r'Avellaneda|Rey de Copas|el Rojo',title+' '+desc,re.I): return None
            date=fecha_articulo(soup,url)
            if not date or not now-timedelta(days=3)<=date<=now+timedelta(hours=2): return None
            # Fragmento corto atribuido al medio; evita copiar el artículo completo.
            sentences = re.split(r'(?<=[.!?])\s+', desc.strip())
            excerpt=next((sentence for sentence in sentences if 8 <= len(sentence.split()) <= 22), '')
            if not excerpt:
                excerpt = title.strip().rstrip('.!?') + '.'
                excerpt = ' '.join(excerpt.split()[:22]).rstrip(' ,;:.') + '.'
            return dict(titulo=title,fecha=date.astimezone(ZoneInfo('America/Argentina/Buenos_Aires')).date().isoformat(),url=url,imagen=urljoin(url,img),guion=f'Según {name}, {excerpt}',published=date.isoformat())
        except Exception as e:
            print(f'Artículo omitido: {url}: {e}')
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        links=[item for group in pool.map(enlaces,FUENTES) for item in group]
    with ThreadPoolExecutor(max_workers=8) as pool:
        candidates=[r for r in pool.map(articulo,links) if r]
    selected=[]
    for row in sorted(candidates,key=lambda r:r['published'],reverse=True):
        if any(repetida(row,old) for old in previous+selected): continue
        row.pop('published')
        selected.append(row)
        if len(selected)==5: break
    print(f'{len(selected)} noticias nuevas seleccionadas.')
    return selected


def registrar_publicacion():
    rows=[json.loads(line) for line in (BASE/'noticias.txt').read_text(encoding='utf-8').splitlines() if line.strip()]
    old=json.loads(HISTORIAL.read_text(encoding='utf-8')) if HISTORIAL.exists() else []
    HISTORIAL.write_text(json.dumps(old+[{'url':r['url'],'titulo':r['titulo'],'fecha':r['fecha']} for r in rows],ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def guardar(rows):
    with sqlite3.connect(BASE/'noticias.db') as db:
        db.execute('CREATE TABLE IF NOT EXISTS noticias (url TEXT PRIMARY KEY, titulo TEXT, fecha TEXT, imagen TEXT, guion TEXT)')
        db.executemany('INSERT OR REPLACE INTO noticias VALUES (:url,:titulo,:fecha,:imagen,:guion)',rows)
    (BASE/'noticias.txt').write_text('\n'.join(json.dumps(r,ensure_ascii=False) for r in rows)+'\n',encoding='utf-8')

def font(size,bold=False):
    candidates=[Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/('arialbd.ttf' if bold else 'arial.ttf'),Path('/usr/share/fonts/truetype/dejavu')/('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')]
    return ImageFont.truetype(str(next(p for p in candidates if p.exists())),size)

def wrap(draw,text,f,width):
    lines=[]; line=''
    for word in text.split():
        test=(line+' '+word).strip()
        if draw.textlength(test,font=f)>width and line: lines.append(line); line=word
        else: line=test
    return '\n'.join(lines+[line])

def tarjeta(row,photo,out,i,preview):
    im = Image.new('RGB', (W,H), '#21090e')
    d = ImageDraw.Draw(im)
    d.rectangle((0,0,W,235),fill='#a90825')
    d.text((68,55),'ROJO AL DÍA',font=font(82,True),fill='white')
    d.text((70,168),'INDEPENDIENTE  /  FÚTBOL',font=font(28,True),fill='#ffd4db')
    with Image.open(photo) as src:
        pic = ImageOps.contain(ImageOps.exif_transpose(src).convert('RGB'),(W,850))
        im.paste(pic,((W-pic.width)//2,265+(850-pic.height)//2))
    d.rectangle((70,1158,156,1167),fill='#ff3b58')
    d.text((70,1213),row['fecha'],font=font(33),fill='#ffb8c5')
    d.multiline_text((66,1289),wrap(d,row['titulo'],font(72,True),940),font=font(72,True),spacing=14,fill='white')
    d.text((70,1730),'Fuente: '+urlparse(row['url']).netloc.removeprefix('www.'),font=font(32),fill='#ffcad4')
    d.rectangle((70,1820,1010,1827),fill='#532332')
    d.rectangle((70,1820,70+int(940*(i+1)/5),1827),fill='#fc3557')
    im.save(out)

def archivo_voz(text, voice):
    key = hashlib.sha256((voice + '\n' + text).encode()).hexdigest()[:20]
    return BASE / 'voz' / (key + '.mp3')

async def voz(text, path, voice):
    cache = archivo_voz(text, voice)
    if cache.is_file():
        shutil.copyfile(cache, path)
    else:
        import edge_tts
        await edge_tts.Communicate(text, voice, proxy=os.environ.get('HTTPS_PROXY')).save(str(path))
        comprobar_audio(path)
        cache.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, cache)


def duracion(path):
    return float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],text=True))

def comprobar_audio(path):
    result = subprocess.run(
        ['ffmpeg', '-hide_banner', '-i', str(path), '-vn', '-af', 'volumedetect',
         '-f', 'null', '-'], capture_output=True, text=True, check=True)
    peak = re.search(r'max_volume: ([-.0-9]+) dB', result.stderr)
    if not peak or float(peak.group(1)) < -45:
        raise RuntimeError(f'La pista está vacía o inaudible: {path.name}')


def generar_video(rows, voice=VOICE):
    # Primero sintetiza las cinco voces. Las transiciones siguen el relato.
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        temp = Path(folder)
        tracks = []
        for i, row in enumerate(rows):
            audio = temp / f'voz{i}.mp3'
            print('Narrando:', row['titulo'], flush=True)
            asyncio.run(voz(row['guion'], audio, voice))
            comprobar_audio(audio)
            tracks.append((audio, duracion(audio)))
        pause = .35
        total = sum(seconds for _, seconds in tracks) + pause * len(rows)
        target = 60 if len(rows) >= 4 and total >= 32 else min(60, max(15, total))
        tempo = sum(seconds for _, seconds in tracks) / (target - pause * len(rows))
        clips = []
        for i, (row, (audio, seconds)) in enumerate(zip(rows, tracks)):
            length = seconds / tempo + pause
            photo = BASE / row.get('foto_local', '')
            if not photo.is_file():
                photo = temp / f'foto{i}.jpg'
                photo.write_bytes(fetch(row['imagen']).content)
            card = temp / f'escena{i}.png'
            tarjeta(row, photo, card, i, False)
            clip = temp / f'clip{i}.mp4'
            run('ffmpeg','-v','error','-y','-loop','1','-framerate','24','-i',card,
                '-i',audio,'-map','0:v','-map','1:a','-t',str(length),
                '-vf',f'fade=in:0:5,fade=t=out:st={length-.20}:d=.20'.replace('d=.20','d=0.20'),
                '-af',f'atempo={tempo:.8f},apad','-c:v','libx264','-threads','2',
                '-preset','veryfast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-ar','44100',clip)
            comprobar_audio(clip)
            clips.append(clip)
        listing = temp / 'clips.txt'
        listing.write_text(''.join(f"file '{clip.name}'\n" for clip in clips))
        movie = temp / 'final.mp4'
        run('ffmpeg','-v','error','-y','-f','concat','-safe','1','-i',listing,
            '-c','copy','-movflags','+faststart',movie)
        if abs(duracion(movie)-target)>1:
            raise RuntimeError('La duración quedó fuera del rango previsto.')
        comprobar_audio(movie)
        dest = BASE / 'short_output.mp4'
        movie.replace(dest)
        print('Video terminado:', dest)
        return str(dest)


def subir_a_youtube(video_path):
    # Las dependencias de Google solo se necesitan para subir el video.
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    print("Conectando con la API de YouTube...")
    
    client_id = os.environ.get("YOUTUBE_CLIENT_ID")
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET")
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        raise ValueError("Faltan credenciales en las variables de entorno (Secrets).")

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret
    )

    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": f"Rojo al Día | Independiente | {datetime.now(ZoneInfo('America/Argentina/Buenos_Aires')).strftime('%d/%m/%Y')} #Shorts",
            "description": "Noticias de Independiente. Fuentes:\n" + "\n".join(json.loads(line)["url"] for line in (BASE/"noticias.txt").read_text(encoding="utf-8").splitlines() if line.strip()) + "\n#Shorts",
            "tags": ["Shorts", "Automatizacion", "Python"],
            "categoryId": "17" # People & Blogs
        },
        "status": {
            "privacyStatus": "public" # Cambialo a "public" cuando confirmes que anda joya
        }
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")

    print("Subiendo video a YouTube...")
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"Progreso de subida: {int(status.progress() * 100)}%")

    print(f"¡Short subido con éxito! ID del video: {response.get('id')}")

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--actualizar', action='store_true', help='Buscar cinco noticias nuevas')
    mode.add_argument('--guardadas', action='store_true', help='Usar el guion incluido (predeterminado)')
    parser.add_argument('--voz', choices=[VOICE,'es-MX-JorgeNeural'], default=VOICE)
    parser.add_argument('--subir', action='store_true')
    args = parser.parse_args()
    if args.actualizar:
        rows = noticias_web()
        if not rows:
            print("Sin novedades: no se genera ni se sube otro video.")
            (BASE/"short_output.mp4").unlink(missing_ok=True)
            raise SystemExit(0)
    else:
        rows = [json.loads(line) for line in (BASE/'noticias.txt').read_text(encoding='utf-8').splitlines() if line.strip()]
    guardar(rows)
    (BASE/'guion.txt').write_text('\n\n'.join(row['titulo']+'\n'+row['guion'] for row in rows),encoding='utf-8')
    video = generar_video(rows, args.voz)
    if args.subir:
        subir_a_youtube(video)
