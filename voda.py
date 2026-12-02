import os, re, time, secrets, sqlite3, threading, webbrowser, mimetypes
from pathlib import Path
from functools import wraps
from flask import Flask, g, request, session, jsonify, render_template, send_from_directory, send_file
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE=Path(__file__).resolve().parent
DB=BASE/'voda.sqlite3'; UP=BASE/'uploads'; UP.mkdir(exist_ok=True)
app=Flask(__name__,template_folder='templates')
key=BASE/'.secret_key'
if os.getenv('SECRET_KEY'): app.secret_key=os.getenv('SECRET_KEY')
elif key.exists(): app.secret_key=key.read_text()
else: app.secret_key=secrets.token_hex(32); key.write_text(app.secret_key)
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',MAX_CONTENT_LENGTH=20*1024*1024+200000,PERMANENT_SESSION_LIFETIME=2592000)
SCHEMA='''PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,username TEXT UNIQUE COLLATE NOCASE,password_hash TEXT,first_name TEXT DEFAULT '',last_name TEXT DEFAULT '',bio TEXT DEFAULT '',avatar TEXT DEFAULT '',theme TEXT DEFAULT 'cosmic',created INTEGER);
CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,text TEXT DEFAULT '',image TEXT DEFAULT '',created INTEGER);
CREATE TABLE IF NOT EXISTS likes(user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,post_id INTEGER REFERENCES posts(id) ON DELETE CASCADE,PRIMARY KEY(user_id,post_id));
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,sender_id INTEGER REFERENCES users(id) ON DELETE CASCADE,receiver_id INTEGER REFERENCES users(id) ON DELETE CASCADE,text TEXT,created INTEGER,file_name TEXT DEFAULT '',file_path TEXT DEFAULT '',file_type TEXT DEFAULT '',file_size INTEGER DEFAULT 0);'''
with sqlite3.connect(DB) as c:
    c.executescript(SCHEMA)
    cols={r[1] for r in c.execute('PRAGMA table_info(messages)')}
    for col,decl in [('file_name',"TEXT DEFAULT ''"),('file_path',"TEXT DEFAULT ''"),('file_type',"TEXT DEFAULT ''"),('file_size','INTEGER DEFAULT 0'),('reply_to','INTEGER DEFAULT NULL')]:
        if col not in cols:c.execute(f'ALTER TABLE messages ADD COLUMN {col} {decl}')
def getdb():
    if 'db' not in g:
        g.db=sqlite3.connect(DB,timeout=15);g.db.row_factory=sqlite3.Row;g.db.execute('PRAGMA foreign_keys=ON')
    return g.db
@app.before_request
def before():getdb()
@app.teardown_request
def close(e):
    c=g.pop('db',None)
    if c:c.close()
def fail(s,n=400):return jsonify(error=s),n
def data():
    d=request.get_json(silent=True);return d if isinstance(d,dict) else {}
def me():
    return getdb().execute('SELECT id,username,first_name,last_name,bio,avatar,theme,created FROM users WHERE id=?',(session.get('uid'),)).fetchone() if session.get('uid') else None
def obj(r):return dict(r) if r else None
def auth(fn):
    @wraps(fn)
    def wrapped(*a,**k):
        if not me():return fail('Сначала войдите',401)
        g.user=me();return fn(*a,**k)
    return wrapped
@app.before_request
def request_guard():
    if request.path.startswith('/api/') and request.method in ('POST','PUT','DELETE') and request.headers.get('X-Requested-With')!='XMLHttpRequest':return fail('Запрос отклонён',403)
@app.get('/')
def home():return render_template('index.html')
@app.get('/api/info')
def info():return jsonify(name='Voda',version='1.0',api='/api',status='running')
@app.get('/api/me')
def api_me():return jsonify(user=obj(me()))
@app.post('/api/register')
def register():
    d=data();u=str(d.get('username','')).strip();p=str(d.get('password',''))
    if not re.fullmatch(r'[A-Za-z0-9_А-Яа-яЁё]{3,20}',u):return fail('Юзернейм: 3–20 букв, цифр или _')
    if len(p)<8:return fail('Пароль должен быть не короче 8 символов')
    try:
        cur=getdb().execute('INSERT INTO users(username,password_hash,created) VALUES(?,?,?)',(u,generate_password_hash(p),int(time.time())));getdb().commit()
    except sqlite3.IntegrityError:return fail('Юзернейм уже занят')
    session.clear();session.permanent=True;session['uid']=cur.lastrowid
    return jsonify(user=obj(me()))
@app.post('/api/login')
def login():
    d=data();r=getdb().execute('SELECT * FROM users WHERE username=?',(str(d.get('username','')).strip(),)).fetchone()
    if not r or not check_password_hash(r['password_hash'],str(d.get('password',''))):return fail('Неверный юзернейм или пароль',401)
    session.clear();session.permanent=True;session['uid']=r['id'];return jsonify(user=obj(me()))
@app.post('/api/logout')
@auth
def logout():session.clear();return jsonify(ok=True)
@app.put('/api/profile')
@auth
def profile():
    d=data();t=str(d.get('theme','cosmic'));username=str(d.get('username',g.user['username'])).strip()
    if t not in ('cosmic','green','orange','light','dark'):return fail('Неизвестная тема')
    if not re.fullmatch(r'[A-Za-z0-9_А-Яа-яЁё]{3,20}',username):return fail('Юзернейм: 3–20 букв, цифр или _')
    try:
        getdb().execute('UPDATE users SET username=?,first_name=?,last_name=?,bio=?,theme=? WHERE id=?',(username,str(d.get('first_name',''))[:40],str(d.get('last_name',''))[:40],str(d.get('bio',''))[:240],t,g.user['id']));getdb().commit()
    except sqlite3.IntegrityError:return fail('Этот юзернейм уже занят')
    return jsonify(user=obj(me()))
def save_image(f,prefix):
    if not f or not f.filename:return ''
    ext=Path(secure_filename(f.filename)).suffix.lower()
    if ext not in ('.jpg','.jpeg','.png','.webp'):raise ValueError('Разрешены JPG, PNG, WEBP')
    raw=f.read(8*1024*1024+1)
    if len(raw)>8*1024*1024:raise ValueError('Максимальный размер 8 МБ')
    try:
        from PIL import Image
        import io
        im=Image.open(io.BytesIO(raw));im.verify();im=Image.open(io.BytesIO(raw));im.thumbnail((1800,1800))
        fmt='WEBP' if ext=='.webp' else ('JPEG' if ext in ('.jpg','.jpeg') else 'PNG')
        out=io.BytesIO();im.convert('RGB' if fmt=='JPEG' else 'RGBA').save(out,fmt,quality=88);raw=out.getvalue();ext={ 'WEBP':'.webp','JPEG':'.jpg','PNG':'.png'}[fmt]
    except ImportError:pass
    except Exception:raise ValueError('Файл не является корректным изображением')
    name=prefix+'_'+secrets.token_hex(12)+ext;(UP/name).write_bytes(raw);return name
@app.post('/api/avatar')
@auth
def avatar():
    try:n=save_image(request.files.get('image'),'avatar')
    except ValueError as e:return fail(str(e))
    if not n:return fail('Выберите изображение')
    getdb().execute('UPDATE users SET avatar=? WHERE id=?',(n,g.user['id']));getdb().commit();return jsonify(user=obj(me()))
@app.get('/uploads/<path:name>')
def upload(name):
    if Path(name).name!=name:return fail('Файл не найден',404)
    return send_from_directory(UP,name)
@app.get('/api/users')
@auth
def users():
    q='%'+request.args.get('q','')[:30]+'%'
    rows=getdb().execute('SELECT id,username,first_name,last_name,bio,avatar,theme,created FROM users WHERE username LIKE ? OR first_name LIKE ? OR last_name LIKE ? ORDER BY id DESC LIMIT 40',(q,q,q)).fetchall()
    return jsonify(users=[obj(r) for r in rows if r['id']!=g.user['id']])
@app.get('/api/users/<username>')
@auth
def user(username):
    r=getdb().execute('SELECT id,username,first_name,last_name,bio,avatar,theme,created FROM users WHERE username=?',(username,)).fetchone()
    if not r:return fail('Пользователь не найден',404)
    return jsonify(user={**obj(r),'posts':getdb().execute('SELECT COUNT(*) FROM posts WHERE user_id=?',(r['id'],)).fetchone()[0]})
POSTSQL='''SELECT p.*,u.username,u.first_name,u.last_name,u.avatar,(SELECT COUNT(*) FROM likes WHERE post_id=p.id) likes,EXISTS(SELECT 1 FROM likes WHERE post_id=p.id AND user_id=:uid) liked FROM posts p JOIN users u ON u.id=p.user_id'''
def postobj(r,uid):return dict(id=r['id'],user_id=r['user_id'],username=r['username'],first_name=r['first_name'],last_name=r['last_name'],avatar=r['avatar'],text=r['text'],image=r['image'],created=r['created'],likes=r['likes'],liked=bool(r['liked']),mine=r['user_id']==uid)
@app.get('/api/posts')
@auth
def posts():
    rows=getdb().execute(POSTSQL+' WHERE p.id<:before ORDER BY p.id DESC LIMIT 40',{'uid':g.user['id'],'before':request.args.get('before',type=int) or 2**62}).fetchall()
    return jsonify(posts=[postobj(r,g.user['id']) for r in rows])
@app.post('/api/posts')
@auth
def create_post():
    txt=request.form.get('text','').strip()
    try:img=save_image(request.files.get('image'),'post')
    except ValueError as e:return fail(str(e))
    if not txt and not img:return fail('Добавьте текст или фото')
    if len(txt)>2000:return fail('Максимум 2000 символов')
    cur=getdb().execute('INSERT INTO posts(user_id,text,image,created) VALUES(?,?,?,?)',(g.user['id'],txt,img,int(time.time())));getdb().commit()
    r=getdb().execute(POSTSQL+' WHERE p.id=:id',{'uid':g.user['id'],'id':cur.lastrowid}).fetchone()
    return jsonify(post=postobj(r,g.user['id']))
@app.delete('/api/posts/<int:pid>')
@auth
def delete_post(pid):
    r=getdb().execute('SELECT image FROM posts WHERE id=? AND user_id=?',(pid,g.user['id'])).fetchone()
    if not r:return fail('Пост не найден',404)
    getdb().execute('DELETE FROM posts WHERE id=?',(pid,));getdb().commit()
    if r['image']:(UP/r['image']).unlink(missing_ok=True)
    return jsonify(ok=True)
@app.post('/api/posts/<int:pid>/like')
@auth
def like(pid):
    if not getdb().execute('SELECT 1 FROM posts WHERE id=?',(pid,)).fetchone():return fail('Пост не найден',404)
    cur=getdb().execute('DELETE FROM likes WHERE user_id=? AND post_id=?',(g.user['id'],pid));liked=cur.rowcount==0
    if liked:getdb().execute('INSERT INTO likes VALUES(?,?)',(g.user['id'],pid))
    getdb().commit();return jsonify(liked=liked,likes=getdb().execute('SELECT COUNT(*) FROM likes WHERE post_id=?',(pid,)).fetchone()[0])
@app.get('/api/messages/contacts')
@auth
def contacts():
    rows=getdb().execute('''SELECT DISTINCT u.id,u.username,u.first_name,u.last_name,u.bio,u.avatar,u.theme,u.created FROM users u JOIN messages m ON (m.sender_id=u.id AND m.receiver_id=?) OR (m.receiver_id=u.id AND m.sender_id=?) ORDER BY m.id DESC''',(g.user['id'],g.user['id'])).fetchall()
    return jsonify(users=[obj(r) for r in rows])
@app.get('/api/messages/<int:other>')
@auth
def get_messages(other):
    if other==g.user['id'] or not getdb().execute('SELECT 1 FROM users WHERE id=?',(other,)).fetchone():return fail('Пользователь не найден',404)
    rows=getdb().execute('SELECT m.*,u.username FROM messages m JOIN users u ON u.id=m.sender_id WHERE (sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?) ORDER BY id DESC LIMIT 100',(g.user['id'],other,other,g.user['id'])).fetchall()
    result=[]
    for r in reversed(rows):
        reply=None
        if r['reply_to']:
            rr=getdb().execute('SELECT m.text,m.file_name,u.username FROM messages m JOIN users u ON u.id=m.sender_id WHERE m.id=?',(r['reply_to'],)).fetchone()
            if rr: reply={'text':rr['text'] or '', 'file_name':rr['file_name'] or '', 'username':rr['username']}
        result.append(dict(id=r['id'],username=r['username'],text=r['text'] or '',created=r['created'],mine=r['sender_id']==g.user['id'],file_name=r['file_name'] or '',file_type=r['file_type'] or '',file_size=r['file_size'] or 0,file_url=('/message-files/'+r['file_path']) if r['file_path'] else '',reply=reply))
    return jsonify(messages=result)
@app.post('/api/messages/<int:other>')
@auth
def send_message(other):
    if other==g.user['id'] or not getdb().execute('SELECT 1 FROM users WHERE id=?',(other,)).fetchone():return fail('Пользователь не найден',404)
    # FormData is multipart even when no file is attached. Read text from form first.
    # JSON remains supported for API clients.
    payload=data() if request.is_json else request.form
    txt=str(payload.get('text','')).strip()
    if len(txt)>2000:return fail('Максимум 2000 символов')
    reply_to=request.form.get('reply_to',type=int)
    if reply_to:
        allowed=getdb().execute('SELECT id FROM messages WHERE id=? AND ((sender_id=? AND receiver_id=?) OR (sender_id=? AND receiver_id=?))',(reply_to,g.user['id'],other,other,g.user['id'])).fetchone()
        if not allowed:return fail('Нельзя ответить на это сообщение')
    f=request.files.get('file')
    file_name=file_path=file_type='';file_size=0
    if f and f.filename:
        original=Path(f.filename).name.replace('\\','_').strip()[:180]
        ext=Path(secure_filename(original)).suffix.lower()
        blocked={'.exe','.com','.bat','.cmd','.msi','.scr','.ps1','.sh','.vbs','.js','.jar','.php','.py','.html','.htm'}
        if ext in blocked:return fail('Этот тип файла нельзя отправить из соображений безопасности')
        raw=f.read(20*1024*1024+1)
        if len(raw)>20*1024*1024:return fail('Максимальный размер файла — 20 МБ')
        if not raw:return fail('Выбран пустой файл')
        if ext in ('.png','.jpg','.jpeg','.webp','.gif'):
            try:
                from PIL import Image
                import io
                im=Image.open(io.BytesIO(raw));im.verify()
            except ImportError:pass
            except Exception:return fail('Файл изображения повреждён или имеет неверный формат')
        file_name=original or ('file'+ext)
        file_type=mimetypes.guess_type(file_name)[0] or 'application/octet-stream'
        file_size=len(raw);file_path='chat_'+secrets.token_hex(18)+(ext or '.bin')
        (UP/file_path).write_bytes(raw)
    if not txt and not file_path:return fail('Напишите сообщение или прикрепите файл')
    cur=getdb().execute('INSERT INTO messages(sender_id,receiver_id,text,created,file_name,file_path,file_type,file_size,reply_to) VALUES(?,?,?,?,?,?,?,?,?)',(g.user['id'],other,txt,int(time.time()),file_name,file_path,file_type,file_size,reply_to));getdb().commit()
    return jsonify(ok=True,id=cur.lastrowid)
@app.post('/api/messages/<int:other>/forward/<int:message_id>')
@auth
def forward_message(other,message_id):
    if other==g.user['id'] or not getdb().execute('SELECT 1 FROM users WHERE id=?',(other,)).fetchone():return fail('Пользователь не найден',404)
    source=getdb().execute('SELECT * FROM messages WHERE id=? AND (sender_id=? OR receiver_id=?)',(message_id,g.user['id'],g.user['id'])).fetchone()
    if not source:return fail('Сообщение не найдено или недоступно',404)
    cur=getdb().execute('INSERT INTO messages(sender_id,receiver_id,text,created,file_name,file_path,file_type,file_size) VALUES(?,?,?,?,?,?,?,?)',(g.user['id'],other,source['text'] or '',int(time.time()),source['file_name'] or '',source['file_path'] or '',source['file_type'] or '',source['file_size'] or 0))
    getdb().commit()
    return jsonify(ok=True,id=cur.lastrowid)
@app.get('/message-files/<path:name>')
@auth
def message_file(name):
    if Path(name).name!=name:return fail('Файл не найден',404)
    r=getdb().execute('SELECT file_name,file_type FROM messages WHERE file_path=? AND (sender_id=? OR receiver_id=?)',(name,g.user['id'],g.user['id'])).fetchone()
    if not r or not (UP/name).is_file():return fail('Файл не найден',404)
    inline=r['file_type'] in ('image/png','image/jpeg','image/webp','image/gif')
    return send_file(UP/name,mimetype=r['file_type'] or 'application/octet-stream',as_attachment=not inline,download_name=r['file_name'] or 'attachment')
@app.after_request
def headers(r):
    r.headers.setdefault('X-Content-Type-Options','nosniff');r.headers.setdefault('X-Frame-Options','DENY');r.headers.setdefault('Referrer-Policy','same-origin')
    if request.path.startswith('/api/'):r.headers['Cache-Control']='no-store'
    return r
if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=8000);p.add_argument('--no-browser',action='store_true');a=p.parse_args()
    url=f"http://{'127.0.0.1' if a.host=='0.0.0.0' else a.host}:{a.port}"
    print('\\nVODA — ЛОКАЛЬНЫЙ СЕРВЕР\\nСайт: '+url+'\\nAPI сайта: '+url+'/api\\nПроверка: '+url+'/api/info\\n')
    if not a.no_browser:threading.Timer(1,lambda:webbrowser.open(url)).start()
    app.run(host=a.host,port=a.port,debug=False,threaded=True)
