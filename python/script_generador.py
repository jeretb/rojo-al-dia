import hashlib
import argparse, asyncio, json, re, sqlite3, subprocess, tempfile, shutil, os
from pathlib import Path
from urllib.parse import urljoin, urlparse
from datetime import datetime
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
    r.raise_for_status(); return r

def noticias_web():
    # Extrae enlaces de artículos, no los menús ni publicidad.
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(fetch(SITE).text,'html.parser')
    urls=list(dict.fromkeys(urljoin(SITE,a['href']) for a in soup.select('a[href]') if re.search(r'/noticias/\d+_',a['href']) and urlparse(urljoin(SITE,a['href'])).hostname==urlparse(SITE).hostname))
    rows=[]
    for url in urls[:12]:
        try:
            s=BeautifulSoup(fetch(url).text,'html.parser')
            title=s.select_one('h2'); title=title.get_text(' ',strip=True) if title else ''
            if title in ('Fútbol', 'Noticias'): continue
            meta=s.select_one('meta[property="og:description"]'); desc=meta.get('content','') if meta else ''
            if not desc or len(desc.split())<8:
                p=next((p for p in s.select('p') if len(p.get_text(' ',strip=True).split())>=12),None)
                desc=p.get_text(' ',strip=True) if p else ''
            imgs=[urljoin(url,a.get('href') or a.get('src') or a.get('data-src') or '') for a in s.select('a[href],img[src],img[data-src]')]
            img=next((i for i in imgs if '/img/noticias/' in i),'')
            if not img:
                m=s.select_one('meta[property="og:image"]'); img=urljoin(url,m.get('content','')) if m else ''
            if not title or not desc or not img: continue
            date=next((x.get_text(' ',strip=True) for x in s.select('h5,time') if re.search(r'\d+ de \w+ de \d{4}',x.get_text(' ',strip=True))), '')
            # Resumen extractivo: conserva hechos y evita inventar resultados.
            sentences=re.split(r'(?<=[.!?])\s+',desc)
            summary=' '.join(sentences[:2]).strip()
            if len(summary.split()) > 42:
                summary=sentences[0].strip()
            if not summary: continue
            rows.append(dict(titulo=title,fecha=date,url=url,imagen=img,guion=summary))
            if len(rows)==5: break
        except Exception as e: print('Artículo omitido:',e)
    if len(rows)<5: raise RuntimeError('No se encontraron cinco artículos completos; revisá la web o usá --guardadas.')
    return rows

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
        tempo = sum(seconds for _, seconds in tracks) / (60 - pause * len(rows))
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
        if abs(duracion(movie)-60)>1:
            raise RuntimeError('La duración quedó fuera del rango de 59 a 61 segundos.')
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
            "title": f"Rojo al Día | Independiente | {datetime.now().strftime('%d/%m/%Y')} #Shorts",
            "description": "Noticias de Independiente. Fuentes: https://clubaindependiente.com.ar/futbol #Shorts",
            "tags": ["Shorts", "Automatizacion", "Python"],
            "categoryId": "17" # People & Blogs
        },
        "status": {
            "privacyStatus": "private" # Cambialo a "public" cuando confirmes que anda joya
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
    else:
        rows = [json.loads(line) for line in (BASE/'noticias.txt').read_text(encoding='utf-8').splitlines() if line.strip()]
    guardar(rows)
    (BASE/'guion.txt').write_text('\n\n'.join(row['titulo']+'\n'+row['guion'] for row in rows),encoding='utf-8')
    video = generar_video(rows, args.voz)
    if args.subir:
        subir_a_youtube(video)
