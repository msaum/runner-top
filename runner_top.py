#!/usr/bin/env python3
"""Read-only GitHub Actions monitor."""
import argparse, json, re, select, subprocess, sys, termios, time, tty
from concurrent.futures import ThreadPoolExecutor
import os, io, base64
from functools import lru_cache
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    Image = None
from collections import defaultdict, deque
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text
from rich.live import Live

def run(*args):
    p = subprocess.run(args, capture_output=True, text=True, timeout=15)
    if p.returncode:
        raise RuntimeError((p.stderr.strip() or 'command failed').splitlines()[-1][:180])
    return p.stdout

from datetime import datetime
from collections import Counter
from dataclasses import dataclass

@dataclass
class Job:
    state: str
    pool: str
    runner: str
    name: str
    ref: str
    start: float | None

def api(path):
    return json.loads(run('gh','api','--hostname','github.com',path))

def discover_repo():
    """Pick the most recently pushed accessible repo with an active workflow."""
    page = 1
    while True:
        repos = api(f'user/repos?sort=pushed&direction=desc&per_page=100&page={page}')
        for repo in repos:
            if repo.get('archived') or repo.get('disabled'):
                continue
            name = repo['full_name']
            try:
                number = 1
                while True:
                    result = api(f'repos/{name}/actions/workflows?per_page=100&page={number}')
                    if any(w['state'] == 'active' for w in result['workflows']):
                        return name
                    if number * 100 >= result['total_count']:
                        break
                    number += 1
            except RuntimeError as error:
                if 'rate limit' in str(error).lower() or not re.search(r'HTTP (403|404)', str(error)):
                    raise
        if len(repos) < 100:
            raise RuntimeError('No accessible active workflows found. Check gh auth status or pass -R OWNER/REPO.')
        page += 1


def pages(path,key):
    result=[]
    for page in range(1,11):
        data=api(f'{path}{"&" if "?" in path else "?"}per_page=100&page={page}')
        result.extend(data[key])
        if len(result)>=data['total_count']:
            return result,False
        if len(data[key])<100:
            break
    return result,True

def job_info(workflow,job):
    pr=workflow.get('pull_requests') or []
    ref=f"PR #{pr[0]['number']}" if pr else workflow.get('head_branch') or workflow['head_sha'][:8]
    merge=re.match(r'gh-readonly-queue/.+/pr-(\d+)-',ref)
    if merge: ref=f'PR #{merge[1]}'
    start=job.get('started_at') if job['status']=='in_progress' else None
    return Job(job['status'],job.get('runner_group_name') or ','.join(job.get('labels') or []) or 'Unassigned',
               job.get('runner_name') or '—',f"{workflow['name']} / {job['name']}",ref,
               datetime.fromisoformat(start.replace('Z','+00:00')).timestamp() if start else None)

def collect(a):
    root=f'repos/{a.repo}/actions/runs'
    active={}
    notes=[]
    jobs={}
    with ThreadPoolExecutor(4) as workers:
        lists=[workers.submit(pages,root+'?status='+s,'workflow_runs')
               for s in ('queued','in_progress','waiting','pending')]
        recent=workers.submit(api,root+'?per_page=30&status=completed')
        for task in lists:
            runs,partial=task.result()
            if partial: notes.append('Incomplete run list')
            active.update((r['id'],r) for r in runs)
        done=recent.result()['workflow_runs']
        if len(active)>60: notes.append('Showing 60 active runs')
        tasks=[(r,workers.submit(pages,f"{root}/{r['id']}/jobs",'jobs'))
               for r in list(active.values())[:60]]
        for workflow,task in tasks:
            try:
                rows,partial=task.result()
                if partial: notes.append('Incomplete job list')
                for j in rows:
                    if j['status']!='completed':
                        jobs[j['id']]=job_info(workflow,j)
            except Exception as exc:
                notes.append(str(exc))
    return (list(jobs.values()),done,len(active)),list(dict.fromkeys(notes))

def elapsed(job):
    return max(0,int(time.time()-job.start)) if job.start else 0

def totals(streams):
    data,notes,_=next(iter(streams.values()))
    if data is None: return (None,None,None),True
    jobs=data[0]
    running=[j for j in jobs if j.state=='in_progress']
    return (len(running),sum(j.state=='queued' for j in jobs),
            max((elapsed(j) for j in running),default=0)/60),bool(notes)

def demo_source(tick):
    import math
    jobs=[]
    for i in range(5+round(3*math.sin(tick/6))):
        jobs.append(Job('in_progress',['linux','web'][i%2],f'ci-runner-{i+1}',
                        ['Build / Test','Web / Lint'][i%2],f'PR #{100+i}',
                        time.time()-60-(tick*5+i*77)%600))
    for i in range(round(2+2*math.cos(tick/4))):
        jobs.append(Job('queued','linux','—','Build / Test',f'PR #{201+i}',None))
    return (jobs,[dict(conclusion='success',name='Build')]*9+[dict(conclusion='failure',name='Web')],len(jobs)),[]

def graphs(history, width, height):
    depth = max(1, min(6, (height-10)//3))
    gutter = 18 if width >= 60 else 13
    span = max(1, min(720, width-4-gutter))
    window = list(history)[-span:]
    step = 12 if span <= 120 else 24 if span <= 240 else 60
    axis = [' '] * span
    for age in range(0, span, step):
        label = 'now' if not age else f'−{age//12}m'
        end = span-age
        if end >= len(label):
            axis[end-len(label):end] = label
    lines = []
    for i, (label, unit, color) in enumerate([
            ('Running', '', 'bright_cyan'), ('Queued', '', 'bright_magenta'),
            ('Longest', 'm', 'bright_green')]):
        samples = [(v[i], partial) for v,partial in window]
        peak = max((v for v,_ in samples if v is not None), default=None)
        def fmt(v):
            return '—' if v is None else str(v) if i < 2 else f'{v:.1f}'
        current, partial = samples[-1]
        heading = f'{label} {fmt(current)}{unit if current is not None else ""}'
        if partial:
            heading += '*'
        for row in range(1, depth+1):
            caption = heading if row == 1 else f'peak {fmt(peak)}' if row == 2 else ''
            line = Text(caption[:gutter-1].ljust(gutter-1), 'bold '+color if row == 1 else 'dim')
            line.append('│', 'dim')
            for col in range(span):
                age = span-1-col
                grid = '┊' if age and age % step == 0 else ' '
                if age >= len(samples):
                    line.append(grid, 'bright_black')
                    continue
                value, missing = samples[-1-age]
                level = max(1, round(value*8*depth/peak)) if value else 0
                block = ' ▁▂▃▄▅▆▇█'[max(0,min(8,level-8*(depth-row)))]
                if row == depth and not value:
                    block = '·' if value is None else '─'
                if block == ' ':
                    line.append(grid, 'bright_black')
                else:
                    line.append(block, 'yellow' if missing else color)
            lines.append(line)
    lines.append(Text('5s/sample'.ljust(gutter-1)+'└'+''.join(axis), 'dim'))
    return lines


def render(a,streams,width,height,offset,history):
    title=('DEMO  ' if a.demo else '')+'RUNNER TOP'+('  /  '+a.repo if a.repo else '')
    data,notes,stamp=next(iter(streams.values()))
    lines=[Text(n,'yellow') for n in notes[:2]]
    if data is not None:
        jobs,done,count=data
        outcomes=Counter(r['conclusion'] for r in done)
        failed=[r for r in done if r['conclusion'] in ('failure','timed_out','startup_failure')]
        other=len(done)-len(failed)-outcomes['success']
        lines.append(Text(f"{stamp}  {count} active runs  •  Last {len(done)} finished   ",'dim')+
                     Text(f"{outcomes['success']} passed  ",'green')+Text(f"{len(failed)} failed  ",'red')+Text(f"{other} other"))
        if not jobs and not notes: lines.append(Text('No active jobs','dim'))
        pools=defaultdict(list)
        for j in jobs: pools[j.pool].append(j)
        for pool,items in sorted(pools.items()):
            states=Counter(j.state for j in items)
            lines.append(Text(pool,'bold bright_cyan')+Text('   '+'  '.join(f'{n} {s.replace("in_progress","running")}' for s,n in states.items()),'dim'))
            for j in sorted(items,key=lambda j:(j.state,-elapsed(j))):
                duration=f'{elapsed(j)//60}:{elapsed(j)%60:02}' if j.start else '—'
                state='running' if j.state=='in_progress' else j.state
                info=Text(f'  {state:8} {duration:>6}  ','green' if j.start else 'yellow')
                info.append(j.runner+'  ','bright_magenta')
                info.append((j.ref if len(j.ref)<=16 else j.ref[:15]+'…')+'  ','cyan')
                if info.cell_len+len(j.name)>width-4:
                    lines.append(info)
                    info=Text('     ')
                info.append(j.name)
                lines.append(info)
        if failed:
            lines.append(Text('Recent failed workflows','bold red'))
            for r in failed[:5]:
                lines.append(Text(f"  #{r.get('run_number','—')}  {r['name']}  {r.get('head_branch') or ''}"))
    pinned=graphs(history,width,height)
    if a.graphics and (not a.once or a.png):
        pinned=a.graphics.prepare(history,width,min(height,36) if a.once else height,a.png)
    if history[-1][1]:
        pinned.append(Text('* Partial data • missing samples shown in yellow','yellow'))
    limit=max(1,height-3-len(pinned))
    offset=min(max(0,offset),max(0,len(lines)-limit))
    footer='q quit  ↑↓ scroll  r refresh' if not a.once else 'snapshot'
    if len(lines)>limit: footer+=f'  {offset+1}–{offset+limit}/{len(lines)}'
    for line in lines:
        line.plain=''.join(c if c.isprintable() else ' ' for c in line.plain)
        line.no_wrap=True
        line.overflow='ellipsis'
    return Panel(Group(*pinned,*lines[offset:offset+limit]),title=title,subtitle=footer,border_style='cyan'),offset

@lru_cache(None)
def font(size):
    return ImageFont.truetype('DejaVuSansMono.ttf',size)

def chart(history,cols,rows):
    width,height=cols*12,rows*24
    img=Image.new('RGB',(width,height),'#091422')
    d=ImageDraw.Draw(img)
    margin=142 if cols>=60 else 90
    right=width-24
    count=min(720,max(12,(right-margin)//8))
    data=list(history)[-count:]
    def x(age):
        return right-round(age*(right-margin)/(count-1))
    band=(height-22)//3
    ticks=next(n for n in [12,24,36,60,120] if n*(right-margin)/(count-1)>=76)
    ink='#e2efff'
    muted='#819bb6'
    amber='#ffbf57'
    for i,(label,unit,color) in enumerate([
            ('RUNNING','','#35e3dc'),('QUEUED','','#c79aff'),('LONGEST',' min','#ff9167')]):
        y=i*band
        top=y+8
        base=y+band-8
        rgb=bytes.fromhex(color[1:])
        current,partial=data[-1]
        vals=[v[i] for v,_ in data]
        peak=max((v for v in vals if v is not None),default=None)
        def fmt(v):
            return '—' if v is None else str(v) if i<2 else f'{v:.1f}'
        d.rectangle((0,y+4,3,y+band-4),fill=color)
        d.text((12,y+3),label,font=font(14),fill=color)
        size=20 if margin>100 else 14
        d.text((11,y+band//2),fmt(current[i])+('*' if partial else ''),font=font(size),fill=ink,anchor='lm')
        if unit:
            d.text((margin-10,y+3),unit.strip(),font=font(12),fill=muted,anchor='rt')
        if band>=62:
            d.text((12,base-8),'peak '+fmt(peak),font=font(13),fill=muted)
        for j in range(3):
            gy=top+(base-top)*j//2
            d.line((margin,gy,right,gy),fill='#192f44')
        for age in range(0,count,ticks):
            px=x(age)
            d.line((px,top,px,base),fill='#284159')
            if i==2:
                d.text((px,height-12),f'−{age//12}m' if age else 'now',
                       anchor='mm',font=font(13),fill=muted)
        mask=Image.new('L',img.size)
        m=ImageDraw.Draw(mask)
        segments=[]
        prev=None
        for idx,v in enumerate(vals):
            if v is None:
                prev=None
                continue
            point=(x(len(vals)-1-idx),base-round(v/(peak or 1)*(base-top)))
            if prev:
                m.polygon([prev,point,(point[0],base),(prev[0],base)],fill=255)
                segments.append((prev,point,amber if data[idx][1] else color))
            elif len(vals)==1:
                m.rectangle((point[0]-4,point[1],point[0],base),fill=255)
            prev=point
        tint=Image.new('RGB',img.size)
        brush=ImageDraw.Draw(tint)
        for py in range(top,base+1):
            alpha=.06+.48*(base-py)/(base-top)
            brush.line((margin,py,right,py),fill=tuple(round(a*alpha+b*(1-alpha)) for a,b in zip(rgb,(9,20,34))))
        img.paste(tint,mask=mask)
        for p,q,c in segments:
            d.line((p,q),fill=c,width=3)
        if prev:
            px,py=prev
            d.ellipse((px-5,py-5,px+5,py+5),fill=amber if partial else color)
            d.ellipse((px-2,py-2,px+2,py+2),fill=ink)
    return img.resize((width*3//4,height*3//4),Image.Resampling.LANCZOS)

class Graphics:
    key=None
    pending=''
    payload=''
    ident=os.getpid()
    def prepare(self,history,width,height,path):
        cols=max(20,width-4)
        rows=max(8,min(24,height//2))
        key=(cols,rows,tuple(history))
        if key!=self.key:
            self.key=key
            img=chart(history,cols,rows)
            if path:
                img.save(path,'PNG')
                return [Text('Charts saved to '+path)]
            buf=io.BytesIO()
            img.save(buf,format='PNG',compress_level=2)
            encoded=base64.b64encode(buf.getvalue()).decode()
            frames=[]
            for j in range(0,len(encoded),4096):
                header=(f'a=T,f=100,i={self.ident},p=1,c={cols},r={rows},C=1,q=2,' if j==0 else 'q=2,')
                frames.append(f'\033_G{header}m={int(j+4096<len(encoded))};{encoded[j:j+4096]}\033\\')
            self.pending=self.payload=''.join(frames)
        return [Text('') for _ in range(rows)]

    def show(self):
        if self.payload:
            sys.stdout.write('\0337\033[2;3H'+self.payload+'\0338')
            sys.stdout.flush()
            self.pending=''

    def clear(self):
        sys.stdout.write(f'\033_Ga=d,d=I,i={self.ident},q=2;\033\\')
        sys.stdout.flush()

def supports_kitty():
    """Ask the active terminal, including any multiplexer, for direct RGB support."""
    old = termios.tcgetattr(sys.stdin)
    try:
        tty.setcbreak(sys.stdin, termios.TCSANOW)
        sys.stdout.write('\033_Gi=31,s=1,v=1,a=q,t=d,f=24;AAAA\033\\\033[c')
        sys.stdout.flush()
        deadline = time.monotonic() + .45
        reply = b''
        while len(reply) < 4096:
            wait = deadline - time.monotonic()
            if wait <= 0 or not select.select([sys.stdin], [], [], wait)[0]:
                break
            chunk = os.read(0, 512)
            if not chunk:
                break
            reply += chunk
            if re.search(rb'\x1b\[\?[0-9;]*c', reply):
                break
        return bool(re.search(rb'\x1b_Gi=31(?:,[^;]*)?;OK\x1b\\', reply))
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSANOW, old)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('-R','--repo',help='GitHub OWNER/REPO (otherwise discover by latest push)')
    p.add_argument('--once',action='store_true')
    p.add_argument('--demo',action='store_true')
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--kitty',action='store_true',help='force Kitty graphics in interactive mode')
    mode.add_argument('--text',action='store_true',help='use text charts without probing the terminal')
    mode.add_argument("--png",help="save chart snapshot and exit")
    a=p.parse_args()
    if a.png: a.once=True
    if a.repo is None:
        try:
            a.repo = '' if a.demo else discover_repo()
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as exc:
            p.error(f'GitHub discovery failed: {exc}')
    if not (a.demo and not a.repo) and (not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+',a.repo) or a.repo.split('/')[1] in ('.','..')):
        p.error('expected OWNER/REPO')
    console=Console()
    a.once |= not (console.is_terminal and sys.stdin.isatty())
    graphics=None
    if a.png or (not a.once and not a.text and (a.kitty or supports_kitty())):
        try:
            if Image is None or not hasattr(Image,'Resampling'):
                raise ImportError('Pillow 9.1+ required')
            font(14)
            graphics=Graphics()
        except (ImportError,OSError) as exc:
            if a.png or a.kitty:
                p.error(f'Graphics require Pillow and DejaVu Sans Mono ({exc})')
    a.graphics=graphics
    sources={a.repo:(collect,30)}
    streams={a.repo:(None,['Loading GitHub Actions…'],'')}
    futures={}
    due=dict.fromkeys(sources,0)
    offset=0
    history=deque(maxlen=720)
    start=time.monotonic()
    last_tick=-1
    if a.demo:
        for tick in range(-120,0):
            history.append(totals({a.repo:(*demo_source(tick),'demo')}))
    def refresh():
        nonlocal last_tick
        tick=int((time.monotonic()-start)//5)
        for key,(func,interval) in sources.items():
            if a.demo:
                if tick!=last_tick:
                    streams[key]=(*demo_source(tick),time.strftime('%H:%M:%S'))
                continue
            if key not in futures and time.monotonic()>=due[key]:
                futures[key]=pool.submit(func,a)
            if key in futures and (a.once or a.demo or futures[key].done()):
                future=futures.pop(key)
                try: groups,notes=future.result()
                except Exception as e: groups,notes=None,[str(e)]
                streams[key]=(groups,notes,time.strftime('%H:%M:%S'))
                due[key]=time.monotonic()+max(interval,4*groups[2] if groups else 60)
        sample=totals(streams)
        if tick == last_tick:
            history[-1]=sample
        else:
            for _ in range(min(history.maxlen,tick-last_tick-1)):
                history.append(((None,None,None),True))
            history.append(sample)
            last_tick=tick
        return render(a,streams,console.width,100000 if a.once else console.height,offset,history)
    with ThreadPoolExecutor(2) as pool:
        if a.once:
            console.print(refresh()[0])
            if streams[a.repo][0] is None: raise SystemExit(1)
            return
        old=termios.tcgetattr(sys.stdin)
        try:
            tty.setcbreak(sys.stdin)
            previous=None
            with Live(console=console,screen=True,auto_refresh=False,redirect_stdout=not graphics) as live:
                while True:
                    view,offset=refresh()
                    frame=(console.size,offset,last_tick,tuple(id(v) for v in streams.values()))
                    if not graphics or previous!=frame or graphics.pending:
                        live.update(view,refresh=True)
                        if graphics: graphics.show()
                        previous=frame
                    if select.select([sys.stdin],[],[],.25)[0]:
                        key=os.read(0,32)
                        if key in (b'q',b'Q',b''): break
                        if key in (b'j',b'\x1b[B'): offset+=1
                        if key in (b'k',b'\x1b[A'): offset-=1
                        if key==b'r': due=dict.fromkeys(sources,0)
        finally:
            if graphics: graphics.clear()
            termios.tcsetattr(sys.stdin,termios.TCSADRAIN,old)

if __name__=='__main__':
    try: main()
    except KeyboardInterrupt: pass
