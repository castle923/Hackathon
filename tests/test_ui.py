"""Isolated Edge CDP regression: python -B test_ui.py (requires websockets)."""
import argparse
import asyncio
import base64
import json
import math
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.request
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

try:
    import websockets
except ModuleNotFoundError:  # optional browser regression; skipped by unittest discovery without it
    websockets = None
from artifacts import Artifacts
from demo_files import FILES
from engine import Engine
from git_delivery import init_target, sync_once
from server import Handler, Hub, save_team_origin
from team_lan_state import publish_lan


EDGE = Path(os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe'
PRIVATE_TOPIC = '격리 시험의 다른 실행'
PRIVATE_EVENT = '다른 실행에서만 볼 수 있는 기록'
LIVE_TOPIC = '격리 브라우저에서 CSV 정리 도구 만들기'
DIRECT_TOPIC = '격리 브라우저에서 바로 요청한 주제'
JOIN_NAME = '격리 브라우저 팀원'
UPDATED_NAME = '수정한 테스트 팀원'
PARENT_TASK = 'CSV 집계 구현'
CHILD_TASK = '독립 검산 자료'
SEAT_IDS = [str(seat) for seat in range(1, 11)]  # the room has ten Builder seats


class CDP:
    def __init__(self, ws):
        self.ws, self.seq, self.errors = ws, 0, []
        self.api_requests = []

    async def call(self, method, params=None):
        self.seq += 1
        number = self.seq
        await self.ws.send(json.dumps({'id': number, 'method': method, 'params': params or {}}))
        while True:
            msg = json.loads(await asyncio.wait_for(self.ws.recv(), 10))
            if msg.get('method') == 'Runtime.exceptionThrown':
                self.errors.append('uncaught JavaScript exception')
            if msg.get('method') == 'Runtime.consoleAPICalled' and msg.get('params', {}).get('type') in ('error', 'assert'):
                self.errors.append('console error')
            if msg.get('method') == 'Network.requestWillBeSent':
                request = msg['params']['request']
                if '/api/' in request['url']:
                    self.api_requests.append(request['url'].split('/api/', 1)[1].split('?', 1)[0])
            if msg.get('id') == number:
                if 'error' in msg:
                    raise RuntimeError(msg['error']['message'])
                return msg.get('result', {})

    async def evaluate(self, expression):
        result = await self.call('Runtime.evaluate', {'expression': expression, 'returnByValue': True, 'awaitPromise': True})
        if 'exceptionDetails' in result:
            raise RuntimeError('DOM expression failed')
        return result['result'].get('value')

    async def until(self, condition, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if await self.evaluate(condition):
                return
            await asyncio.sleep(.15)
        detail = await self.evaluate("({url:location.origin + location.pathname,title:document.title,ready:document.readyState,connection:document.querySelector('#connection')?.textContent})")
        raise AssertionError('DOM condition timed out: ' + condition + ' ' + str(detail))

    async def viewport(self, width, height, mobile=False):
        await self.call('Emulation.setDeviceMetricsOverride', {'width': width, 'height': height,
                                                               'deviceScaleFactor': 1, 'mobile': mobile})
        await self.until(f'window.innerWidth === {width}')
        sizes = await self.evaluate('({client:document.documentElement.clientWidth, scroll:document.documentElement.scrollWidth})')
        assert sizes['scroll'] <= sizes['client'], f'horizontal overflow at {width}px: {sizes}'

    async def screenshot(self, folder, name):
        if folder is not None:
            result = await self.call('Page.captureScreenshot', {'format': 'png', 'captureBeyondViewport': False})
            with (folder / name).open('xb') as file:
                file.write(base64.b64decode(result['data']))

    async def filter(self, value, kinds):
        await self.evaluate(f"{{const input = document.querySelector('#timeline-filter'); input.value = {json.dumps(value)}; input.dispatchEvent(new Event('change', {{bubbles:true}}));}}")
        actual = await self.evaluate("[...document.querySelectorAll('#timeline > :not([hidden])')].map(e=>e.dataset.kind)")
        assert actual and set(actual) <= set(kinds), (value, actual)

    async def map_shape(self, slot):
        await self.until(f"document.querySelector('#{slot} #agent-map')?.getClientRects().length > 0")
        shape = await self.evaluate("""({maps:document.querySelectorAll('#agent-map').length,
            nodes:[...document.querySelectorAll('#agent-map [data-map-node]')].map(n=>[n.tagName,n.dataset.mapNode]),
            edges:document.querySelectorAll('#agent-map [data-map-edge]').length,
            selected:document.querySelectorAll('#agent-map [data-map-node][aria-pressed=true]').length})""")
        expected = {('BUTTON', name) for name in ('main', *SEAT_IDS)}
        assert shape['maps'] == 1 and shape['edges'] == len(SEAT_IDS) and shape['selected'] == 1, shape
        assert len(shape['nodes']) == len(SEAT_IDS) + 1 and set(map(tuple, shape['nodes'])) == expected, shape

    async def constellation(self):
        expression = """(() => {
            const map=document.querySelector('#agent-map');
            const center=node=>{const r=node.getBoundingClientRect(); return {x:r.left+r.width/2,y:r.top+r.height/2};};
            const main=center(map.querySelector('[data-map-node=main] canvas.agent-model'));
            return [...map.querySelectorAll('g.constellation[data-branch]')].map(group=>{
                const id=group.dataset.branch, path=group.querySelector('path[data-map-edge]');
                if (!path) return {id, missing:true};
                const matrix=path.getScreenCTM();
                const point=distance=>{const p=path.getPointAtLength(distance); return new DOMPoint(p.x,p.y).matrixTransform(matrix);};
                const a=point(0), b=point(path.getTotalLength()), seat=center(map.querySelector(`[data-map-node="${id}"] canvas.agent-model`));
                const distance=(p,q)=>Math.hypot(p.x-q.x,p.y-q.y);
                return {id, edge:path.dataset.mapEdge, stars:group.querySelectorAll('circle.constellation-star').length,
                    start:distance(a,main), end:distance(b,seat)};
            });})()"""
        for _ in range(30):
            result = await self.evaluate(expression)
            if len(result) == len(SEAT_IDS) and all(x.get('edge') == x['id'] and x['stars'] == 2 and x['start'] < 8 and x['end'] < 8 for x in result):
                break
            await asyncio.sleep(.1)
        assert {x['id'] for x in result} == set(SEAT_IDS), result
        assert all(x.get('edge') == x['id'] and x['stars'] == 2 and x['start'] < 8 and x['end'] < 8 for x in result), result

    async def map_select(self, name, key=None):
        await self.map_fit()
        node = f"#agent-map button[data-map-node='{name}']"
        await self.until(f"document.querySelector({json.dumps(node)})?.getClientRects().length > 0")
        if key is None:
            await self.evaluate(f'document.querySelector({json.dumps(node)}).click()')
        else:
            await self.evaluate(f'document.querySelector({json.dumps(node)}).focus()')
            await self.press(key)
            assert await self.evaluate(f'document.activeElement === document.querySelector({json.dumps(node)})')
        await self.until(f"document.querySelector({json.dumps(node)}).getAttribute('aria-pressed') === 'true'")
        return await self.evaluate("""({name:document.querySelector('#map-detail-name').textContent.trim(),
            body:document.querySelector('#map-detail-body').textContent.trim(),
            list:document.querySelector('#map-detail-list').textContent.trim()})""")

    async def press(self, key):
        code, virtual = {'Enter': ('Enter', 13), ' ': ('Space', 32), 'Escape': ('Escape', 27)}[key]
        info = {'key': key, 'code': code, 'windowsVirtualKeyCode': virtual, 'nativeVirtualKeyCode': virtual}
        text = {'Enter': '\r', ' ': ' '}.get(key)
        await self.call('Input.dispatchKeyEvent', {**info, 'type': 'keyDown' if text else 'rawKeyDown', **({'text': text, 'unmodifiedText': text} if text else {})})
        await self.call('Input.dispatchKeyEvent', {**info, 'type': 'keyUp'})

    async def map_fit(self):
        await self.evaluate("document.querySelector('#map-fit').click()")
        await self.map_default_camera()

    async def map_default_camera(self):
        await self.until("""{const map=document.querySelector('#agent-map'), transform=getComputedStyle(document.querySelector('.map-world')).transform;
            const matrix=new DOMMatrixReadOnly(transform === 'none' ? undefined : transform), floor=Number(map.dataset.fitScale || 1);
            document.querySelector('#map-zoom-level').textContent.trim() === `${Math.round(floor*100)}%` &&
            map.dataset.cameraMoving === 'false' && Math.abs(matrix.a-floor) < .002;}""")

    async def map_centered(self, name):
        try:
            await self.until(f"""{{const box = document.querySelector('.map-canvas').getBoundingClientRect();
            const node = document.querySelector('#agent-map [data-map-node="{name}"]').getBoundingClientRect();
            const transform = getComputedStyle(document.querySelector('.map-world')).transform;
            document.querySelector('#map-zoom-level').textContent.trim() === '135%' &&
            transform !== 'none' && new DOMMatrixReadOnly(transform).a > 1.25 &&
            Math.abs(box.left + box.width / 2 - node.left - node.width / 2) < 12 &&
            Math.abs(box.top + box.height / 2 - node.top - node.height / 2) < 12;}}""")
        except AssertionError:
            detail = await self.evaluate(f"""(() => {{const map=document.querySelector('#agent-map');
                const node=map.querySelector('[data-map-node="{name}"]'); const canvas=map.querySelector('.map-canvas');
                const world=map.querySelector('.map-world'); const rect=e=>{{const r=e.getBoundingClientRect(); return [r.left,r.top,r.width,r.height];}};
                return {{selected:map.dataset.selectedNode,zoom:document.querySelector('#map-zoom-level').textContent, moving:map.dataset.cameraMoving,
                    node:rect(node),canvas:rect(canvas),world:rect(world),transform:getComputedStyle(world).transform,
                    scroll:[canvas.scrollLeft,canvas.scrollTop,world.scrollLeft,world.scrollTop],offsetParent:node.offsetParent?.className, goal:cameraGoal.button?.dataset.mapNode, motion:cameraMotionEnabled()}};}})()""")
            raise AssertionError(f'map_centered diagnostic: {detail}')

    async def map_zoom_controls(self):
        floor = await self.evaluate("Math.round(Number(document.querySelector('#agent-map').dataset.fitScale || 1)*100) + '%'")
        for control, expected in (('in', '175%'), ('out', floor)):
            await self.evaluate(f"{{const control = document.querySelector('#map-zoom-{control}'); for (let n=0; n<12; n++) control.click();}}")
            assert await self.evaluate("document.querySelector('#map-zoom-level').textContent.trim()") == expected
        await self.map_default_camera()

    async def pointer_click(self, selector):
        position = await self.evaluate(f"""(() => {{const element = document.querySelector({json.dumps(selector)});
            element.scrollIntoView({{block:'center'}}); const r = element.getBoundingClientRect();
            return {{x:r.left+r.width/2, y:r.top+r.height/2}};}})()""")
        for kind in ('mouseMoved', 'mousePressed', 'mouseReleased'):
            await self.call('Input.dispatchMouseEvent', {'type': kind, **position,
                'button': 'left' if kind != 'mouseMoved' else 'none', 'clickCount': 1 if kind != 'mouseMoved' else 0})

    async def camera_frames(self, selector, start, end, screenshots=None):
        await self.evaluate("""window.qaFrames = []; window.qaCameraListener = e => {
            const m = new DOMMatrixReadOnly(getComputedStyle(document.querySelector('.map-world')).transform);
            window.qaFrames.push({scale:e.detail.scale, progress:e.detail.progress, matrix:m.a, visibility:document.visibilityState});
        }; window.addEventListener('flowroom-camera', window.qaCameraListener);""")
        await self.pointer_click(selector)
        if screenshots is not None:
            await asyncio.sleep(.3)
            await self.screenshot(screenshots, 'public-3d-mid.png')
        await self.until("window.qaFrames.some(f => f.progress === 1)")
        frames = await self.evaluate("window.removeEventListener('flowroom-camera', window.qaCameraListener); window.qaFrames")
        middle = [f for f in frames if .05 < f['progress'] < .95]
        assert len(middle) >= 3 and len({round(f['matrix'], 3) for f in middle}) >= 3, frames
        assert all(min(start, end) - .002 <= f['matrix'] <= max(start, end) + .002 for f in frames), frames
        await self.until(f"Math.abs(new DOMMatrixReadOnly(getComputedStyle(document.querySelector('.map-world')).transform).a - {end}) < .002")
        assert abs(frames[0]['matrix'] - start) < .05, frames
        assert (middle[-1]['matrix'] - middle[0]['matrix']) * (end - start) > .05, frames
        print(f"Camera {start:.2f} -> {end:.2f}: {len(middle)} intermediate rendered frames", flush=True)

    async def map_models(self):
        # Main planet and the ten seat stars; Main's sub-agent moons are checked with the planet's orbit.
        await self.until("[...document.querySelectorAll('#agent-map canvas.agent-model')].filter(c => !c.closest('.moon') && c.dataset.rendered === '3d').length === 11")
        models = await self.evaluate("""[...document.querySelectorAll('#agent-map canvas.agent-model')].filter(c => !c.closest('.moon')).map(canvas => {
            const r = canvas.getBoundingClientRect();
            const pixels = canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
            let opaque = 0, clear = 0, hash = 2166136261, core = 2166136261;
            for (let y=0; y<canvas.height; y++) for (let x=0; x<canvas.width; x++) {
                const i = (y*canvas.width+x)*4; if (pixels[i+3]) opaque++; else clear++;
                for (let c=0; c<4; c++) {
                    hash = Math.imul(hash ^ pixels[i+c], 16777619) >>> 0;
                    if (x >= canvas.width*.25 && x < canvas.width*.75 && y >= canvas.height*.25 && y < canvas.height*.75)
                        core = Math.imul(core ^ pixels[i+c], 16777619) >>> 0;
                }
            }
            const cx=canvas.width/2, cy=canvas.height/2, h=canvas.height;
            const sample=(x,y)=>{let sum=0, n=0; for (let dy=-2; dy<=2; dy++) for (let dx=-2; dx<=2; dx++) {
                const i=(Math.round(y+dy)*canvas.width+Math.round(x+dx))*4+3; sum+=pixels[i] || 0; n++; } return sum/n;};
            const axes=[[.31,0],[-.31,0],[0,.31],[0,-.31]].map(([x,y])=>sample(cx+x*h,cy+y*h));
            const diagonals=[[.24,.24],[.24,-.24],[-.24,.24],[-.24,-.24]].map(([x,y])=>sample(cx+x*h,cy+y*h));
            const ring=[-1,1].map(sign=>{let max=0; for (let x=.53; x<=.62; x+=.01) for(let y=.12; y<=.24; y+=.01) {
                const px=Math.round(cx+sign*x*h),py=Math.round(cy-sign*y*h);
                if (px>=0 && px<canvas.width && py>=0 && py<canvas.height) max=Math.max(max,pixels[(py*canvas.width+px)*4+3]); } return max;});
            return {node:canvas.closest('[data-map-node]')?.dataset.mapNode, width:r.width, height:r.height,
                rendered:canvas.dataset.rendered, opaque, clear, hash, core, axes, diagonals, ring};
        })""")
        assert {m['node'] for m in models} == {'main', *SEAT_IDS}, models
        assert all(m['rendered'] == '3d' and m['width'] > 0 and m['height'] > 0 for m in models), models
        assert all(m['opaque'] > 0 and m['clear'] > 0 for m in models), 'model canvases must contain nonblank shapes'
        for model in models:
            assert sum(alpha > 10 for alpha in model['axes']) >= 3, model
            diagonal_count = sum(alpha > 10 for alpha in model['diagonals'])
            assert diagonal_count >= 3 if model['node'] == 'main' else diagonal_count <= 1, model
            assert max(model['ring']) > 5 if model['node'] == 'main' else max(model['ring']) <= 5, model
        assert len({m['hash'] for m in models}) == len(models), 'model canvases must contain distinct rendered images'
        return {m['node']: {'core':m['core'], 'full':m['hash']} for m in models}

    async def orbit_hashes(self):
        return await self.evaluate("""(() => {const map=document.querySelector('#agent-map');
            // Off-screen canvases are not animated (IntersectionObserver), so only sample what is on screen.
            const hash=(canvas,threshold)=>{const r=canvas?.getBoundingClientRect();
                if (!canvas || !canvas.getClientRects().length || r.bottom <= 0 || r.top >= innerHeight) return null;
                const w=canvas.width,h=canvas.height,p=canvas.getContext('2d').getImageData(0,0,w,h).data;
                let value=2166136261; for (let y=0; y<h; y++) for (let x=0; x<w; x++) {
                    if (Math.abs(x-w/2)<h*threshold) continue;
                    const i=(y*w+x)*4; for (let c=0;c<4;c++) value=Math.imul(value ^ p[i+c],16777619) >>> 0;
                } return value;};
            return {map:hash(map.querySelector('[data-map-node=main] canvas'),.48),
                detail:map.dataset.selectedNode === 'main' ? hash(document.querySelector('#smoke-detail'),0) : null};})()""")

    async def model_motion(self, moving):
        await self.call('Page.bringToFront')
        await self.evaluate("document.querySelector('#agent-map').scrollIntoView({block:'center', behavior:'instant'})")
        await self.until("document.visibilityState === 'visible'")
        await asyncio.sleep(.5)
        camera = await self.evaluate("getComputedStyle(document.querySelector('.map-world')).transform")
        first = await self.map_models()
        orbit = await self.orbit_hashes()
        orbit_samples = {key:{value} for key,value in orbit.items() if value is not None}
        changes = {node: False for node in first}
        deadline = time.monotonic() + (4 if moving else .5)  # thirteen canvases share the frame budget
        while True:
            await asyncio.sleep(.15 if moving else .5)
            sample = await self.map_models()
            for key, value in (await self.orbit_hashes()).items():
                if key in orbit_samples:
                    orbit_samples[key].add(value)
            assert camera == await self.evaluate("getComputedStyle(document.querySelector('.map-world')).transform"), 'camera moved during smoke check'
            for node in first:
                changes[node] |= (first[node]['core'] != sample[node]['core'] if moving else first[node] != sample[node])
            if not moving or (all(changes.values()) and all(len(values) >= 3 for values in orbit_samples.values())) or time.monotonic() >= deadline:
                break
        state = await self.evaluate("({hidden:document.hidden, visibility:document.visibilityState, enabled:cameraMotionEnabled(), pressed:document.querySelector('#map-motion-toggle').getAttribute('aria-pressed'), detail:(()=>{const d=document.querySelector('#smoke-detail'), r=d.getBoundingClientRect(); return {rendered:d.dataset.rendered, top:r.top, bottom:r.bottom, left:r.left, right:r.right, w:d.width, h:d.height, vw:innerWidth, vh:innerHeight, scrollY, panelHidden:d.closest('[hidden]')?.id ?? null};})()})")
        assert all(value == moving for value in changes.values()), (moving, changes, state)
        assert all(len(values) >= 3 if moving else len(values) == 1 for values in orbit_samples.values()), (moving, orbit_samples, state)
        print(f'Orbit samples (map/detail): { {key:len(values) for key,values in orbit_samples.items()} }', flush=True)
        print(f"Smoke model inner pixels {'change' if moving else 'stay fixed'} for all five", flush=True)

    async def smoke_detail(self, main=False):
        # The detail preview sits below the map in the document layout and only renders while on screen.
        await self.evaluate("document.querySelector('#smoke-detail').scrollIntoView({block:'center', behavior:'instant'})")
        await self.until("document.querySelector('#smoke-detail[data-rendered=\"3d\"]')?.getClientRects().length > 0")
        detail = await self.evaluate("""(() => {const canvas=document.querySelector('#smoke-detail');
            const r=canvas.getBoundingClientRect(), w=canvas.width, h=canvas.height, p=canvas.getContext('2d').getImageData(0,0,w,h).data;
            let opaque=0, colors=new Set(), hash=2166136261, left=w, right=0, top=h, bottom=0;
            for (let y=0; y<h; y++) for (let x=0; x<w; x++) { const i=(y*w+x)*4;
                if (p[i+3] > 10) {opaque++; left=Math.min(left,x); right=Math.max(right,x); top=Math.min(top,y); bottom=Math.max(bottom,y);}
                colors.add((p[i]<<16)|(p[i+1]<<8)|p[i+2]); for (let c=0; c<4; c++) hash=Math.imul(hash ^ p[i+c],16777619) >>> 0; }
            const cx=(left+right)/2, cy=(top+bottom)/2, bw=right-left, bh=bottom-top;
            const sample=(x,y)=>p[(Math.round(y)*w+Math.round(x))*4+3];
            const diagonals=[[.29,.29],[.29,-.29],[-.29,.29],[-.29,-.29]].map(([x,y])=>sample(cx+x*Math.min(bw,bh),cy+y*Math.min(bw,bh)));
            return {width:r.width,height:r.height,opaque,colors:colors.size,hash, margins:[left,w-1-right,top,h-1-bottom],
                minDimension:Math.min(w,h),center:sample(cx,cy),diagonals,ratio:bw/bh};})()""")
        assert detail['width'] > 0 and detail['height'] > 0 and detail['opaque'] > 0 and detail['colors'] > 10, detail
        assert min(detail['margins']) > detail['minDimension'] * .01 and detail['center'] > 10, detail
        assert .75 < detail['ratio'] < 1.8, detail
        return detail

    async def watch_connections(self):
        await self.evaluate("""if (window.qaConnectionObserver) window.qaConnectionObserver.disconnect();
            window.qaPulses=[]; window.qaLinks=[]; window.qaPulseStyles=[]; window.qaDemoStars=[];
            window.qaConnectionObserver=new MutationObserver(records=>{for (const r of records) {
                const el=r.target;
                if (r.type === 'childList') for (const node of r.addedNodes) if (node.matches?.('.task-star')) window.qaDemoStars.push({id:node.dataset.taskId,title:node.querySelector('title')?.textContent});
                if (r.attributeName === 'class' && el.classList.contains('is-connecting') && !(r.oldValue || '').split(' ').includes('is-connecting'))
                    { window.qaPulses.push(el.dataset.branch); const trace=el.querySelector('.constellation-trace'); window.qaPulseStyles.push(trace ? {name:getComputedStyle(trace).animationName, visibility:getComputedStyle(trace).visibility} : null); }
                if (r.attributeName === 'data-linked' && el.matches('g.constellation') && el.dataset.linked === 'true') window.qaLinks.push(el.dataset.branch);
            }});
            window.qaConnectionObserver.observe(document.querySelector('#agent-map'), {subtree:true,childList:true,attributes:true,attributeOldValue:true,attributeFilter:['class','data-linked']});""")

    async def dark_palette(self):
        colors = await self.evaluate("""(() => {const css=(selector,property)=>getComputedStyle(document.querySelector(selector))[property];
            return {root:css('html','backgroundColor'),topbar:css('.topbar','backgroundColor'),card:css('.metric','backgroundColor'),
                border:css('.metric','borderTopColor'), muted:css('.intro-header p','color'),text:css('#dashboard-title','color'),
                control:css('#name','borderTopColor')};})()""")
        assert colors == {'root':'rgb(11, 11, 11)', 'topbar':'rgb(26, 26, 26)', 'card':'rgb(26, 26, 26)',
                          'border':'rgb(51, 51, 51)', 'muted':'rgb(217, 217, 217)', 'text':'rgb(255, 255, 255)',
                          'control':'rgb(107, 107, 107)'}, colors
        return colors

    async def task_geometry(self):
        return await self.evaluate("""(() => {const map=document.querySelector('#agent-map'), rect=e=>{const r=e.getBoundingClientRect();
            return {left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
            const stars=[...map.querySelectorAll('.task-star')].map(el=>{const path=el.querySelector('.task-link'), a=path.getPointAtLength(0), b=path.getPointAtLength(path.getTotalLength());
                return {id:el.dataset.taskId,parent:el.dataset.parentId,seat:el.dataset.seat, dx:b.x-a.x,dy:b.y-a.y,
                    x:b.x,y:b.y,point:rect(el.querySelector('.task-point'))};});
            const labels=[...map.querySelectorAll('.node-copy')].map(rect);
            return {stars,labels};})()""")

    async def map_on_mobile(self):
        # Seats nobody is connected to are hidden (visibility: hidden) and parked; only shown nodes must fit.
        outside = await self.evaluate("""[...document.querySelectorAll('#agent-map button[data-map-node]:not([data-present=false])')].filter(node=>{
            const bounds = node.getBoundingClientRect();
            return !(bounds.width > 0 && bounds.height > 0 && bounds.left >= 0 && bounds.right <= innerWidth);
        }).map(node=>{const b=node.getBoundingClientRect(); return [node.dataset.mapNode, node.dataset.present, Math.round(b.left), Math.round(b.right), Math.round(b.width), innerWidth];})""")
        assert not outside, f'agent map buttons fall outside the mobile width: {outside}'

    async def overview_geometry(self):
        info = await self.evaluate("""(() => {const map=document.querySelector('#agent-map'), canvas=map.querySelector('.map-canvas');
            const hint=map.querySelector('#map-hint'), toolbar=map.querySelector('.map-camera-controls').getBoundingClientRect();
            const labels=[...map.querySelectorAll('.seat-node[data-present=true]')].map(node=>{const a=node.querySelector('canvas').getBoundingClientRect();
                const b=node.querySelector('.node-copy').getBoundingClientRect(); return {width:b.width,offset:Math.abs((a.left+a.right-b.left-b.right)/2)};});
            return {hintOutside:!canvas.contains(hint),toolbar:{width:toolbar.width,height:toolbar.height},labels};})()""")
        assert info['hintOutside'] and len(info['labels']) == 4, info
        widths = [entry['width'] for entry in info['labels']]
        assert max(widths)-min(widths) < 1 and all(entry['offset'] < 2 for entry in info['labels']), info
        assert info['toolbar']['width'] <= 340 and info['toolbar']['height'] <= 50, info

    async def map_help(self):
        assert await self.evaluate("document.querySelector('#map-hint').hidden && document.querySelector('#map-help-toggle').getAttribute('aria-expanded') === 'false'")
        canvas = await self.evaluate("[document.querySelector('.map-canvas').getBoundingClientRect().width,document.querySelector('.map-canvas').getBoundingClientRect().height]")
        pos = await self.evaluate("""(() => {const e=document.querySelector('#map-help-toggle'); e.scrollIntoView({block:'center',behavior:'instant'});
            const r=e.getBoundingClientRect(); return {x:r.left+r.width/2,y:r.top+r.height/2};})()""")
        await self.call('Input.dispatchMouseEvent', {'type':'mouseMoved', **pos})
        await self.until("!document.querySelector('#map-hint').hidden")
        await self.call('Input.dispatchMouseEvent', {'type':'mouseMoved','x':0,'y':0})
        await self.until("document.querySelector('#map-hint').hidden")
        await self.pointer_click('#map-help-toggle')
        await self.until("!document.querySelector('#map-hint').hidden && document.querySelector('#map-help-toggle').getAttribute('aria-expanded') === 'true'")
        assert canvas == await self.evaluate("[document.querySelector('.map-canvas').getBoundingClientRect().width,document.querySelector('.map-canvas').getBoundingClientRect().height]")
        await self.press('Escape')
        await self.until("document.querySelector('#map-hint').hidden")
        await self.evaluate("document.querySelector('#map-help-toggle').focus()")
        await self.press('Enter')
        await self.until("!document.querySelector('#map-hint').hidden")
        await self.pointer_click('#dashboard-title')
        await self.until("document.querySelector('#map-hint').hidden")
        pos = await self.evaluate("""(() => {const e=document.querySelector('#map-help-toggle');e.scrollIntoView({block:'center',behavior:'instant'});
            const r=e.getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2};})()""")
        await self.call('Emulation.setTouchEmulationEnabled', {'enabled':True,'maxTouchPoints':1})
        try:
            await self.call('Input.dispatchTouchEvent', {'type':'touchStart','touchPoints':[pos]})
            await self.call('Input.dispatchTouchEvent', {'type':'touchEnd','touchPoints':[]})
            await self.until("!document.querySelector('#map-hint').hidden")
            await self.call('Input.dispatchTouchEvent', {'type':'touchStart','touchPoints':[pos]})
            await self.call('Input.dispatchTouchEvent', {'type':'touchEnd','touchPoints':[]})
            await self.until("document.querySelector('#map-hint').hidden")
        finally:
            await self.call('Emulation.setTouchEmulationEnabled', {'enabled':False})

    async def mobile_layout(self):
        # Seats glide (0.8 s) to their phone positions after a resize; measure once they have settled.
        await asyncio.sleep(1.2)
        geometry = await self.evaluate("""(() => {const map=document.querySelector('#agent-map'), rect=e=>{const r=e.getBoundingClientRect();
            return {left:r.left,right:r.right,top:r.top,bottom:r.bottom};};
            return {nodes:[...map.querySelectorAll('[data-map-node]:not([data-present=false])')].map(rect), controls:rect(map.querySelector('.map-camera-controls')),
                targets:[...map.querySelectorAll('.map-camera-controls :is(button,a)')].filter(e=>e.getClientRects().length).map(rect)};})()""")
        def overlap(a, b):
            return min(a['right'], b['right']) > max(a['left'], b['left']) + 1 and min(a['bottom'], b['bottom']) > max(a['top'], b['top']) + 1
        assert len(geometry['nodes']) == 5, geometry  # Main and the four connected seats; empty seats are hidden
        assert not any(overlap(a, b) for i, a in enumerate(geometry['nodes']) for b in geometry['nodes'][i+1:]), geometry
        assert not any(overlap(node, geometry['controls']) for node in geometry['nodes']), geometry
        assert all(t['right']-t['left'] >= 44 and t['bottom']-t['top'] >= 44 for t in geometry['targets']), geometry

    async def touch_node(self, name):
        selector = f'#agent-map [data-map-node="{name}"] canvas.agent-model'
        point = await self.evaluate(f"""(() => {{const element=document.querySelector({json.dumps(selector)});
            element.scrollIntoView({{block:'center',behavior:'instant'}}); const r=element.getBoundingClientRect();
            return {{x:r.left+r.width/2,y:r.top+r.height/2}};}})()""")
        await self.call('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 1})
        try:
            await self.call('Input.dispatchTouchEvent', {'type':'touchStart', 'touchPoints':[point]})
            await self.call('Input.dispatchTouchEvent', {'type':'touchEnd', 'touchPoints':[]})
        finally:
            await self.call('Emulation.setTouchEmulationEnabled', {'enabled': False})
        await self.until(f"document.querySelector('#agent-map [data-map-node=\"{name}\"]').getAttribute('aria-pressed') === 'true'")
        await self.map_centered(name)

    async def map_metrics(self, discussion, build, review):
        actual = await self.evaluate("""Object.fromEntries([...document.querySelectorAll('#agent-map [data-metric]')]
            .map(box=>[box.dataset.metric,[box.querySelector('[data-count]').textContent.trim(),
                box.querySelector('progress').value, box.querySelector('progress').max]]))""")
        expected = {'discussion': discussion, 'build': build, 'review': review}
        assert {key: result[0] for key, result in actual.items()} == expected, actual
        for key, text in expected.items():
            value, maximum = actual[key][1:]
            if text == '—':
                assert value == 0 and maximum > 0, actual
            else:
                assert [value, maximum] == list(map(int, text.split('/'))), actual

    async def map_motion(self, node, motion, label):
        selector = f'#agent-map [data-map-node="{node}"]'
        await self.until(f"{{const node = document.querySelector({json.dumps(selector)}); node.dataset.motion === {json.dumps(motion)} && node.querySelector('[data-node-status]').textContent.includes({json.dumps(label)});}}")
        if motion in ('working', 'waiting', 'unknown'):
            result = await self.evaluate(f"""(() => {{const node=document.querySelector({json.dumps(selector)});
                return {{bars:node.querySelector('.node-motion').getClientRects().length,
                    status:node.querySelector('[data-node-status]').textContent,
                    statusVisible:node.querySelector('[data-node-status]').getClientRects().length > 0,
                    filter:getComputedStyle(node.querySelector('canvas.agent-model')).filter}};}})()""")
            assert result['bars'] == 0 and result['statusVisible'] and label in result['status'], result
            if motion == 'working':
                assert 'drop-shadow' in result['filter'], result

    async def room_tab(self, name):
        await self.evaluate(f"document.querySelector('#room-{name}-tab').click()")
        await self.until(f"document.querySelector('#room-view').dataset.view === '{name}' && document.querySelector('#room-{name}-tab').getAttribute('aria-pressed') === 'true'")
        if name == 'map':
            await self.map_shape('live-map-slot')
        else:
            await self.until("document.querySelector('#live-map-slot').getClientRects().length === 0 && document.querySelector('#timeline').getClientRects().length > 0")

    async def map_provider(self, provider):
        await self.until("!document.querySelector('#map-provider-control').hidden && document.querySelector('#map-provider').getClientRects().length > 0")
        await self.evaluate(f"{{const select = document.querySelector('#map-provider'); select.value = {json.dumps(provider)}; select.dispatchEvent(new Event('change', {{bubbles:true}}));}}")
        return await self.evaluate("document.querySelector('#map-detail-list').textContent")


class LiveRun:
    def __init__(self, hub):
        self.handler = SimpleNamespace(server=hub)
        self.request = 0

    def call(self, action, *, seat=4, role='main', agent_provider='gemini', **data):
        self.request += 1
        return Handler.backend_call(self.handler, {'seat': seat, 'role': role, 'provider': agent_provider}, action,
                                    {'request_id': f'edge-qa-{self.request}', **data})

    def post(self, run, kind, message, refs=(), **actor_and_data):
        return self.call('post', run_id=run, kind=kind, refs=list(refs), **actor_and_data,
                         sentences=[f'{message} {index}번 근거입니다.' for index in range(1, 16)])['event_id']

    async def build(self, run, cdp, screenshots):
        parent = self.call('delegate', run_id=run, title=PARENT_TASK, paths=list(FILES),
                           assignee=2, provider='codex')['task_id']
        await cdp.until(f"document.querySelector('.task-star[data-task-id=\"{parent}\"]')?.dataset.status === 'pending'")
        await cdp.map_fit()
        one_scale = await cdp.evaluate("Number(document.querySelector('#agent-map').dataset.fitScale)")
        assert one_scale < 1, one_scale
        assert await cdp.evaluate(f"document.querySelector('.task-star[data-task-id=\"{parent}\"]').dataset.parentId === '' && document.querySelector('.task-star[data-task-id=\"{parent}\"]').dataset.seat === '2'")
        codex = {'seat': 2, 'role': 'builder', 'agent_provider': 'codex'}
        claude = {'seat': 3, 'role': 'builder', 'agent_provider': 'claude'}
        parent_lease = self.call('claim', run_id=run, task_id=parent, **codex)['lease']
        await cdp.until(f"document.querySelector('.task-star[data-task-id=\"{parent}\"]')?.dataset.status === 'claimed'")
        await cdp.map_select('2')
        await cdp.map_centered('2')
        child_paths = ['fixtures/intake.csv', 'test_summary_cli.py']
        child = self.call('delegate', run_id=run, parent_id=parent, lease=parent_lease, title=CHILD_TASK,
                          paths=child_paths, assignee=3, provider='claude', **codex)['task_id']
        await cdp.until(f"document.querySelector('.task-star[data-task-id=\"{child}\"]')?.dataset.status === 'pending'")
        await cdp.map_centered('2')
        await cdp.map_fit()
        two_scale = await cdp.evaluate("Number(document.querySelector('#agent-map').dataset.fitScale)")
        assert two_scale < one_scale, (one_scale, two_scale)
        star_geometry = await cdp.task_geometry()
        parent_star = next(x for x in star_geometry['stars'] if x['id'] == str(parent))
        child_star = next(x for x in star_geometry['stars'] if x['id'] == str(child))
        dot = parent_star['dx']*child_star['dx'] + parent_star['dy']*child_star['dy']
        lengths = (parent_star['dx']**2 + parent_star['dy']**2)**.5 * (child_star['dx']**2 + child_star['dy']**2)**.5
        assert lengths and abs(dot / lengths) < .85, star_geometry
        assert await cdp.evaluate("{const c=document.querySelector('.map-canvas').getBoundingClientRect(); [...document.querySelectorAll('.task-star .task-point')].every(p=>{const r=p.getBoundingClientRect(); return r.left >= c.left-1 && r.right <= c.right+1 && r.top >= c.top-1 && r.bottom <= c.bottom+1;});}")
        assert await cdp.evaluate(f"document.querySelector('.task-star[data-task-id=\"{child}\"]').dataset.parentId === '{parent}' && document.querySelector('.task-star[data-task-id=\"{child}\"]').dataset.seat === '3' && document.querySelector('.task-star[data-task-id=\"{child}\"] .task-link').getAttribute('d')")
        child_lease = self.call('claim', run_id=run, task_id=child, **claude)['lease']
        await cdp.until(f"document.querySelector('.task-star[data-task-id=\"{child}\"]')?.dataset.status === 'claimed'")
        await cdp.screenshot(screenshots, 'nested-task-stars.png')
        await cdp.call('Page.reload')
        await cdp.until(f"document.querySelector('.task-star[data-task-id=\"{parent}\"]')?.dataset.status === 'claimed' && document.querySelector('.task-star[data-task-id=\"{child}\"]')?.dataset.parentId === '{parent}'")
        return ((child, child_lease, {p: FILES[p] for p in child_paths}, claude),
                (parent, parent_lease, {p: text for p, text in FILES.items() if p not in child_paths}, codex))

    def candidate(self, run, tasks):
        for task, lease, files, actor in tasks:
            artifact = self.call('artifact_put', run_id=run, task_id=task, lease=lease, files=files, **actor)['artifact']
            self.call('submit', run_id=run, task_id=task, lease=lease, artifact=artifact, **actor,
                      sentences=[f'파일 범위를 확인한 {i}번 결과입니다.' for i in range(1, 16)])
        artifact = self.call('candidate_build', run_id=run)['artifact']
        assert self.call('verify', run_id=run, artifact=artifact)['passed']
        self.call('candidate', run_id=run, artifact=artifact)
        return artifact


def api_status_expr(path, data=None):
    options = {} if data is None else {'method': 'POST', 'headers': {'Content-Type': 'application/json'},
                                       'body': json.dumps(data)}
    return f'fetch({json.dumps(path)}, {json.dumps(options)}).then(response=>response.status)'


def post_json(port, path, data, bearer=None):
    headers = {'Content-Type': 'application/json'}
    if bearer:
        headers['Authorization'] = f'Bearer {bearer}'
    request = urllib.request.Request(f'http://127.0.0.1:{port}{path}', data=json.dumps(data).encode(), headers=headers)
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


async def scenario(port, hub, browser, profile, screenshots):
    portfile = profile / 'DevToolsActivePort'
    for _ in range(100):
        if portfile.exists():
            break
        if browser.poll() is not None:
            raise RuntimeError('Edge exited before starting DevTools')
        await asyncio.sleep(.1)
    debug_port = int(portfile.read_text().splitlines()[0])
    tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{debug_port}/json/list', timeout=3))
    page = next(tab for tab in tabs if tab.get('type') == 'page' and tab.get('url') == 'about:blank')
    async with websockets.connect(page['webSocketDebuggerUrl'], max_size=2_000_000) as ws:
        cdp = CDP(ws)
        await cdp.call('Runtime.enable')
        await cdp.call('Page.enable')
        await cdp.call('Emulation.setFocusEmulationEnabled', {'enabled': True})
        await cdp.call('Network.enable')
        version = (await cdp.call('Browser.getVersion'))['product']
        live = LiveRun(hub)
        other_run = live.call('start', topic=PRIVATE_TOPIC, mode='proposal')['run_id']
        other_event = live.post(other_run, 'proposal', PRIVATE_EVENT, seat=1)
        await cdp.viewport(1440, 960)
        await cdp.call('Network.setBlockedURLs', {'urls': [f'http://127.0.0.1:{port}/api/session']})
        await cdp.call('Page.navigate', {'url': f'http://127.0.0.1:{port}/'})
        await cdp.until("document.readyState === 'complete' && !document.querySelector('#join-view').hidden")
        assert await cdp.evaluate("document.querySelector('#join-form').innerText.includes('운영자의 승인이 필요합니다')")
        await cdp.until("document.querySelector('#join-status').textContent.includes('서버에 연결할 수 없습니다')")
        await cdp.call('Network.setBlockedURLs', {'urls': []})
        await cdp.evaluate("window.dispatchEvent(new Event('online'))")
        await cdp.until("!document.querySelector('#join-status').textContent")
        await cdp.map_shape('public-map-slot')
        assert await cdp.evaluate("Number(document.querySelector('#agent-map').dataset.fitScale || 1) === 1 && document.querySelectorAll('.task-star').length === 0")
        await cdp.overview_geometry()
        await cdp.map_help()
        assert await cdp.evaluate("[...document.querySelectorAll('#agent-map [data-node-status]')].every(e=>{const r=e.getBoundingClientRect(), line=parseFloat(getComputedStyle(e).lineHeight);return r.height <= line+1;})")
        # Main planet at .85, its two sub-agent moons unscaled, ten smaller Gemini seat stars at .7.
        assert await cdp.evaluate("""(() => {const all=[...document.querySelectorAll('#agent-map canvas.agent-model')];
            const moons=[...document.querySelectorAll('#agent-map .main-moons .moon > canvas.agent-model')];
            const scale=c=>new DOMMatrixReadOnly(getComputedStyle(c).transform).a;
            const planet=all.filter(c=>c.closest('[data-map-node=main]') && !moons.includes(c));
            const seats=all.filter(c=>c.closest('.seat-node'));
            return all.length === 13 && moons.length === 2 && planet.length === 1 && seats.length === 10 &&
                all.every(c=>c.getBoundingClientRect().width > 0) && Math.abs(scale(planet[0])-.85)<.001 &&
                seats.every(c=>Math.abs(scale(c)-.7)<.001) &&
                getComputedStyle(document.querySelector('#smoke-detail')).transform === 'none';})()""")
        await cdp.constellation()
        await cdp.map_models()
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'no-preference'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'true'")
        await cdp.model_motion(True)
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'false'")
        await cdp.model_motion(False)
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'no-preference'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'true'")
        await cdp.screenshot(screenshots, 'public-3d-before.png')
        await cdp.camera_frames('#agent-map [data-map-node="2"] canvas.agent-model', 1, 1.35, screenshots)
        await cdp.map_centered('2')
        await cdp.map_models()
        await cdp.screenshot(screenshots, 'public-3d-zoom.png')
        await cdp.camera_frames('#agent-map [data-map-node="2"] canvas.agent-model', 1.35, 1)
        await cdp.map_default_camera()
        await cdp.call('Page.bringToFront')
        await cdp.until("document.visibilityState === 'visible'")
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        try:
            await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'false'")
        except AssertionError:
            state = await cdp.evaluate("({pressed:document.querySelector('#map-motion-toggle').getAttribute('aria-pressed'), reduced:matchMedia('(prefers-reduced-motion: reduce)').matches, enabled:cameraMotionEnabled(), preference:cameraMotionPreference, stored:localStorage.getItem('flowroom-camera-motion'), observed:reducedCameraMotion.matches, hidden:document.hidden, visibility:document.visibilityState, selected:document.querySelector('#agent-map').dataset.selectedNode, moving:document.querySelector('#agent-map').dataset.cameraMoving})")
            raise AssertionError(f'reduced motion diagnostic: {state}; errors: {cdp.errors}')
        await cdp.model_motion(False)
        await cdp.evaluate("window.qaInstant=[]; window.qaInstantListener=e=>window.qaInstant.push(e.detail.progress); window.addEventListener('flowroom-camera',window.qaInstantListener)")
        await cdp.pointer_click('#agent-map [data-map-node="1"] canvas.agent-model')
        instant = await cdp.evaluate("window.removeEventListener('flowroom-camera',window.qaInstantListener); ({moving:document.querySelector('#agent-map').dataset.cameraMoving, frames:window.qaInstant, selected:document.querySelector('#agent-map').dataset.selectedNode})")
        assert instant['moving'] == 'false' and instant['frames'] == [1], instant
        await cdp.map_centered('1')
        await cdp.map_fit()
        await cdp.pointer_click('#map-motion-toggle')
        assert await cdp.evaluate("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'true'")
        await cdp.model_motion(True)
        await cdp.camera_frames('#agent-map [data-map-node="1"] canvas.agent-model', 1, 1.35)
        await cdp.pointer_click('#map-motion-toggle')
        assert await cdp.evaluate("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'false'")
        await cdp.map_fit()
        await cdp.model_motion(False)
        await cdp.evaluate("localStorage.removeItem('flowroom-camera-motion')")
        await cdp.call('Page.reload')
        await cdp.until("!document.querySelector('#join-view').hidden && document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'false'")
        await cdp.call('Emulation.setEmulatedMedia', {'features': []})
        assert await cdp.evaluate("document.documentElement.dataset.theme === 'dark' && document.querySelector('#theme-palette').getClientRects().length === 0")
        dark_indigo = await cdp.dark_palette()
        await cdp.evaluate("document.querySelector('#theme-swap').click()")
        await cdp.until("document.documentElement.dataset.theme === 'light'")
        await cdp.call('Page.reload')
        await cdp.until("!document.querySelector('#join-view').hidden && document.documentElement.dataset.theme === 'light'")
        assert await cdp.evaluate("[...document.querySelector('#theme-palette').options].map(o=>o.value)") == ['indigo', 'ember', 'forest', 'rose', 'teal']
        assert await cdp.evaluate("document.documentElement.dataset.palette === 'indigo' && document.querySelector('#theme-palette').getClientRects().length > 0")
        palettes = {}
        for palette in ('indigo', 'ember', 'forest', 'rose', 'teal'):
            await cdp.evaluate(f"{{const select = document.querySelector('#theme-palette'); select.value = {json.dumps(palette)}; select.dispatchEvent(new Event('change', {{bubbles:true}}));}}")
            assert await cdp.evaluate(f"document.documentElement.dataset.palette === {json.dumps(palette)} && document.documentElement.dataset.theme === 'light'")
            palettes[palette] = await cdp.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--palette-2').trim()")
        assert len(set(palettes.values())) == 5 and all(palettes.values()), palettes
        await cdp.call('Page.reload')
        await cdp.until("document.documentElement.dataset.palette === 'teal' && document.documentElement.dataset.theme === 'light' && document.querySelector('#theme-palette').value === 'teal'")
        await cdp.evaluate("document.querySelector('#theme-swap').click()")
        await cdp.until("document.documentElement.dataset.theme === 'dark' && document.querySelector('#theme-palette').getClientRects().length === 0")
        await cdp.call('Page.reload')
        await cdp.until("document.documentElement.dataset.theme === 'dark' && document.documentElement.dataset.palette === 'teal' && document.querySelector('#theme-palette').getClientRects().length === 0")
        assert await cdp.dark_palette() == dark_indigo
        await cdp.evaluate("document.querySelector('#theme-swap').click()")
        await cdp.until("document.documentElement.dataset.theme === 'light' && document.querySelector('#theme-palette').value === 'teal' && document.querySelector('#theme-palette').getClientRects().length > 0")
        await cdp.evaluate("{const select=document.querySelector('#theme-palette'); select.value='indigo'; select.dispatchEvent(new Event('change', {bubbles:true}));}")
        await cdp.evaluate("document.querySelector('#theme-swap').click()")
        await cdp.until("document.documentElement.dataset.theme === 'dark'")
        assert await cdp.evaluate("document.querySelector('#map-context').textContent.includes('공개 예시')")
        assert await cdp.evaluate("document.querySelectorAll('#preview-panel [data-demo-step]').length") == 4
        if screenshots is not None:
            await asyncio.sleep(1)
        await cdp.screenshot(screenshots, 'anonymous-desktop.png')
        example_main = await cdp.map_select('main')
        assert 'Main Agent' in example_main['name']
        main_detail = await cdp.smoke_detail(main=True)
        assert sum(v > 10 for v in main_detail['diagonals']) >= 3, main_detail
        example_build = await cdp.map_select('2')
        assert '2번 Gemini' in example_build['name'] and '구현 작업' in example_build['list']
        for _ in range(30):
            build_detail = await cdp.smoke_detail()
            if sum(v > 10 for v in build_detail['diagonals']) <= 1:
                break
            await asyncio.sleep(.1)
        else:
            raise AssertionError(f'star detail not rendered: {build_detail}')
        example_review = await cdp.map_select('3', 'Enter')
        assert '3번 Gemini' in example_review['name'] and '교차 검토' in example_review['list']
        for _ in range(30):
            if (await cdp.smoke_detail())['hash'] != build_detail['hash']:
                break
            await asyncio.sleep(.1)
        else:
            raise AssertionError('selected smoke detail did not change with the node')
        assert await cdp.evaluate("document.querySelector('#map-provider-control').hidden")
        assert await cdp.evaluate("[...document.querySelectorAll('#agent-map [data-map-edge]')].every(e=>e.dataset.state === 'idle')")
        await cdp.map_metrics('4/4', '2/4', '0/4')
        for node, motion, label in (('1', 'thinking', '생각 중'), ('2', 'working', '작업 중'), ('3', 'waiting', '대기 중')):
            await cdp.map_motion(node, motion, f'예시 · {label}')
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'no-preference'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'true'")
        await cdp.watch_connections()
        await cdp.evaluate("document.querySelector('#map-preview').click()")
        await cdp.until("document.querySelectorAll('.task-star').length === 7", timeout=12)
        demo_geometry = await cdp.task_geometry()
        stars = demo_geometry['stars']
        roots = [star for star in stars if not star['parent']]
        assert len(roots) == 2 and all(sum(star['parent'] == root['id'] for star in stars) >= 2 for root in roots), stars
        angles = {round(math.atan2(star['dy'], star['dx']), 1) for star in stars}
        assert len(angles) >= 4, stars
        def overlaps(a, b):
            return min(a['right'], b['right']) > max(a['left'], b['left']) and min(a['bottom'], b['bottom']) > max(a['top'], b['top'])
        assert not any(overlaps(star['point'], label) for star in stars for label in demo_geometry['labels']), demo_geometry
        await asyncio.sleep(.2)
        again = await cdp.task_geometry()
        assert [(x['id'],x['x'],x['y']) for x in stars] == [(x['id'],x['x'],x['y']) for x in again['stars']], again
        await cdp.until("document.querySelector('#agent-map').dataset.previewState === 'complete'", timeout=12)
        demo = await cdp.evaluate("({pulses:window.qaPulses, links:window.qaLinks, styles:window.qaPulseStyles, stars:window.qaDemoStars, remaining:document.querySelectorAll('.task-star').length, active:document.querySelectorAll('g.constellation[data-linked=true]').length})")
        assert sorted(demo['pulses']) == ['1','2','3','4'] and set(demo['links']) == {'1','2','3','4'} and demo['active'] == 0 and demo['remaining'] == 0 and len(demo['stars']) == 7 and all(int(star['id']) < 0 and '예시' in star['title'] for star in demo['stars']) and all(style and style['name'] != 'none' and style['visibility'] == 'visible' for style in demo['styles']), demo
        await cdp.watch_connections()
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'false'")
        await cdp.evaluate("document.querySelector('#map-preview').click()")
        assert await cdp.evaluate("document.querySelector('#agent-map').dataset.previewState === 'complete' && document.querySelector('#map-preview-status').textContent.includes('실제 작업은 배정하지 않았습니다') && window.qaPulses.length === 0")
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'no-preference'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'true'")
        await cdp.evaluate("document.querySelector('#preview-panel [data-demo-step]').closest('details').querySelector('summary').click()")
        assert await cdp.evaluate("document.querySelector('#preview-panel [data-demo-step]').closest('details').open")
        titles = set()
        for step in ('discussion', 'build', 'review', 'decision'):
            await cdp.evaluate(f"document.querySelector('#preview-panel [data-demo-step={step}]').click()")
            title = await cdp.evaluate("document.querySelector('#demo-title').textContent.trim()")
            assert title and title not in titles, (step, title)
            assert await cdp.evaluate(f"document.querySelector('#preview-panel [data-demo-step={step}]').getAttribute('aria-pressed') === 'true' && document.querySelectorAll('#preview-panel [data-demo-content]:not([hidden])').length === 1 && !document.querySelector('#preview-panel [data-demo-content={step}]').hidden")
            titles.add(title)
        await cdp.evaluate("document.querySelector('#preview-panel [data-demo-step]').closest('details').querySelector('summary').click()")
        assert not await cdp.evaluate(f'document.body.innerText.includes({json.dumps(PRIVATE_TOPIC)})')
        assert not await cdp.evaluate(f'document.body.innerText.includes({json.dumps(PRIVATE_EVENT)})')
        assert set(cdp.api_requests) == {'session'}, cdp.api_requests
        assert await cdp.evaluate(api_status_expr('/api/call/read', {'run_id': other_run})) == 401
        await cdp.call('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 1})
        for width, height in ((320, 844), (390, 844), (844, 390)):
            await cdp.viewport(width, height, mobile=True)
            await cdp.map_fit()
            await cdp.map_on_mobile()
            await cdp.mobile_layout()
        await cdp.viewport(390, 844, mobile=True)
        await cdp.map_fit()
        await cdp.map_motion('2', 'working', '예시 · 작업 중')
        await cdp.touch_node('2')
        await cdp.map_fit()
        assert (await cdp.map_select('4', ' '))['name'].startswith('4번 Gemini')
        await cdp.evaluate("document.querySelector('a.entry-jump[href=\"#join-title\"]').click()")
        await cdp.until("location.hash === '#join-title' && document.querySelector('#join-title').getBoundingClientRect().top >= 0 && document.querySelector('#join-title').getBoundingClientRect().top < innerHeight")
        await cdp.viewport(1440, 960)

        invite = hub.auth.invite()
        await cdp.evaluate(f"""{{const input = document.querySelector('#invite'); input.value = {json.dumps(invite)};
            input.dispatchEvent(new Event('input', {{bubbles:true}})); document.querySelector('#check-seats').click();}}""")
        await cdp.until("!document.querySelector('#join-seat-options').hidden && document.querySelectorAll('#join-seat-options input[name=seat]').length === 10")
        assert await cdp.evaluate("[...document.querySelectorAll('#join-seat-options input[name=seat]')].map(input => [input.value, input.checked, input.disabled])") == [
            [seat, False, False] for seat in SEAT_IDS
        ]
        await cdp.evaluate(f"""{{document.querySelector('#join-seat-options input[value=\"1\"]').click();
            const input = document.querySelector('#name'); input.value = {json.dumps(JOIN_NAME)};
            input.dispatchEvent(new Event('input', {{bubbles:true}})); document.querySelector('#join-submit').click();}}""")
        await cdp.until("!document.querySelector('#pairing').hidden && document.querySelector('#pair-code').textContent.length > 0")
        assert await cdp.evaluate("document.querySelector('#pairing').innerText.includes('6자리 확인 코드')")
        pending = hub.auth.pending()
        assert len(pending) == 1 and pending[0]['seat'] == 1
        assert await cdp.evaluate("document.querySelector('#join-status').textContent.includes('승인')")
        code = await cdp.evaluate("document.querySelector('#pair-code').textContent")
        await cdp.call('Page.reload')
        await cdp.until("!document.querySelector('#pairing').hidden && document.querySelector('#pair-code').textContent.length > 0")
        assert await cdp.evaluate("document.querySelector('#pair-code').textContent") == code, 'pair code changed on reload'
        assert await cdp.evaluate(api_status_expr('/api/call/read', {})) == 401
        hub.auth.approve(pending[0]['request_id'], code)
        await cdp.evaluate("document.querySelector('#check-approval').click()")
        await cdp.until("!document.querySelector('#room-view').hidden && document.querySelector('#connection').textContent.includes('1번')")
        await cdp.map_shape('live-map-slot')
        await cdp.until(f"document.querySelector('#seats').textContent.includes({json.dumps(JOIN_NAME)})")
        await cdp.evaluate(f"""{{document.querySelector('#profile-panel').open = true;
            const input = document.querySelector('#profile-name'); input.value = {json.dumps(UPDATED_NAME)};
            input.dispatchEvent(new Event('input', {{bubbles:true}})); document.querySelector('#profile-name-form').requestSubmit();}}""")
        map_member = "document.querySelector('#agent-map [data-map-node=\"1\"] .node-member')"
        await cdp.until(f"document.querySelector('#seats').textContent.includes({json.dumps(UPDATED_NAME)}) && "
                        f"{map_member}?.textContent.trim() === {json.dumps(UPDATED_NAME)} && {map_member}.getClientRects().length > 0")
        await cdp.map_select('1')
        await cdp.until(f"document.querySelector('#inspect-member')?.textContent.includes({json.dumps(UPDATED_NAME)})")
        await cdp.map_select('main')
        await cdp.evaluate("document.querySelector('#profile-panel').open = false")
        assert await cdp.evaluate("!document.querySelector('#mobile-connect') || document.querySelector('#mobile-connect').getClientRects().length === 0")
        assert await cdp.evaluate("document.querySelector('#preview-panel').getClientRects().length") == 0
        await cdp.evaluate("document.querySelector('#compose-panel summary').click()")
        await cdp.until("document.querySelector('#topic').getClientRects().length > 0")
        # A topic typed in the browser is a direct request: the central Main Agent merges it into one spec.
        await cdp.evaluate(f"document.querySelector('#topic').value={json.dumps(DIRECT_TOPIC)}; document.querySelector('#start-form button[type=submit]').click()")
        await cdp.until(f"document.querySelector('#topic-heading').textContent === {json.dumps(DIRECT_TOPIC)}")
        assert await cdp.evaluate("document.querySelector('#run-notice').textContent.includes('만들었습니다')")
        steps = await cdp.evaluate("[...document.querySelectorAll('#workflow-steps li')].map(e=>e.textContent.trim())")
        assert steps == ['요청 병합','구현','시험·검토','Main 판정'], (steps, [(r['id'], r['topic'][:12], r['workflow_version'], r['stage']) for r in live.call('read', after=0)['runs']])
        assert await cdp.evaluate("document.querySelectorAll('#workflow-steps [aria-current=step]').length === 1 && document.querySelector('#workflow-steps [aria-current=step]').textContent.trim() === '요청 병합'")
        # The rest of this scenario walks the opt-in five-role flow (Planner, Builder, Reviewer, Tester, Docs) on its own run.
        legacy = live.call('start', topic=LIVE_TOPIC, mode='proposal', seat=1, role='planner')['run_id']
        # Seats 2-4 act through the backend below; seat them so their stars are on the map, as connected members are.
        for seat in (2, 3, 4):
            joined = hub.auth.join({'invite': hub.auth.invite(seat, preapproved=True), 'name': f'{seat}번 시험 팀원', 'seat': seat})
            hub.auth.exchange({'request_id': joined['request_id'], 'secret': joined['secret']})
        await cdp.until(f"[...document.querySelectorAll('#runs button, #runs a, #runs [data-run]')].some(e=>e.textContent.includes({json.dumps(LIVE_TOPIC)}))")
        assert await cdp.evaluate("[...document.querySelectorAll('#workflow-steps li')].length") == 4
        await cdp.call('Page.reload')
        await cdp.until(f"!document.querySelector('#room-view').hidden && document.querySelector('#topic-heading').textContent === {json.dumps(LIVE_TOPIC)}")
        await cdp.until(f"document.querySelector('#seats').textContent.includes({json.dumps(UPDATED_NAME)})")
        await cdp.evaluate("document.querySelector('.bridge').open=true; document.querySelector('#bridge-form button[type=submit]').click()")
        await cdp.until("!document.querySelector('#bridge-result').hidden && document.querySelector('#bridge-code').textContent.length > 10")
        bridge_code = await cdp.evaluate("document.querySelector('#bridge-code').textContent.trim()")
        bridge = post_json(port, '/api/bridge-exchange', {'code': bridge_code})
        await cdp.evaluate("document.querySelector('.bridge').open=false")
        run = next(entry['id'] for entry in live.call('read', after=0)['runs'] if entry['topic'] == LIVE_TOPIC)
        assert run != other_run
        git_origin = Path(hub.db_path).parent / 'ui-test-origin.git'
        assert init_target(hub.db_path, run, git_origin, 'main')['state'] == 'bound'
        await cdp.until("document.querySelector('#git-status').textContent.includes('기준 연결됨')")
        post_json(port, '/api/call/runner_presence', {'run_id': run, 'state': 'idle'}, bridge['token'])
        await cdp.until("document.querySelector('#seats').textContent.includes('Planner 러너 · 대기')")
        await cdp.until("document.querySelector('#workflow-steps [aria-current=step]')?.textContent === 'Planner' && document.querySelector('#next-action').textContent.includes('제안')")
        activity_baseline = live.call('read', run_id=run, after=0)['next_cursor']
        await cdp.map_motion('1', 'unknown', '활동 미확인')
        idle_filter = await cdp.evaluate("getComputedStyle(document.querySelector('[data-map-node=\"1\"] canvas.agent-model')).filter")
        assert await cdp.evaluate("document.querySelectorAll('g.constellation[data-linked=true]').length === 0")
        await cdp.watch_connections()
        for motion, label in (('thinking', '생각 중'), ('working', '작업 중'), ('waiting', '대기 중')):
            post_json(port, '/api/call/activity', {'run_id': run, 'request_id': f'edge-seat1-{motion}', 'state': motion}, bridge['token'])
            await cdp.map_motion('1', motion, f'{label} · Planner 보고')
            if motion == 'working':
                working_filter = await cdp.evaluate("getComputedStyle(document.querySelector('[data-map-node=\"1\"] canvas.agent-model')).filter")
                assert working_filter != idle_filter and 'drop-shadow' in working_filter, (idle_filter, working_filter)
                await cdp.screenshot(screenshots, 'working-rim.png')
            await cdp.until("document.querySelector('g.constellation[data-branch=\"1\"]').dataset.linked === 'true' && document.querySelector('[data-map-node=main]').dataset.linked === 'true' && document.querySelector('[data-map-node=\"1\"]').dataset.linked === 'true'")
            detail = (await cdp.map_select('1'))['body']
            assert all(piece in detail for piece in ('최근 활동', 'Gemini', 'Planner', label))
        await asyncio.sleep(1.2)
        live_connection = await cdp.evaluate("({pulses:window.qaPulses, linked:document.querySelector('g.constellation[data-branch=\"1\"]').dataset.linked, connecting:document.querySelectorAll('g.constellation.is-connecting').length})")
        assert live_connection['pulses'] == ['1'] and live_connection['linked'] == 'true' and live_connection['connecting'] == 0, live_connection
        await cdp.map_provider('codex')
        assert await cdp.evaluate("!document.querySelector('#map-detail-body').textContent.includes('최근 활동')")
        await cdp.map_provider('gemini')
        detail = await cdp.evaluate("document.querySelector('#map-detail-body').textContent")
        assert all(piece in detail for piece in ('최근 활동', 'Gemini', 'Planner', '대기 중'))
        await cdp.map_provider('all')
        with closing(hub.engine.connect()) as db:
            updated = db.execute("UPDATE activities SET expires=? WHERE run_id=? AND seat=1 AND role='planner'",
                                 (time.time() - 1, run)).rowcount
        assert updated == 1, 'expected one isolated activity to expire'
        await cdp.map_motion('1', 'unknown', '활동 미확인')
        await cdp.until("document.querySelector('g.constellation[data-branch=\"1\"]').dataset.linked !== 'true' && document.querySelector('[data-map-node=main]').dataset.linked !== 'true'")
        assert '최근 활동' not in (await cdp.map_select('1'))['body']
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        await cdp.until("document.querySelector('#map-motion-toggle').getAttribute('aria-pressed') === 'false'")
        await cdp.watch_connections()
        post_json(port, '/api/call/activity', {'run_id': run, 'request_id': 'edge-seat1-reduced', 'state': 'working'}, bridge['token'])
        await cdp.until("document.querySelector('g.constellation[data-branch=\"1\"]').dataset.linked === 'true'")
        reduced_filter = await cdp.evaluate("getComputedStyle(document.querySelector('[data-map-node=\"1\"] canvas.agent-model')).filter")
        assert reduced_filter != idle_filter and 'drop-shadow' in reduced_filter, (idle_filter, reduced_filter)
        await asyncio.sleep(.3)
        assert await cdp.evaluate("window.qaPulses.length === 0 && document.querySelectorAll('g.constellation.is-connecting').length === 0 && document.querySelector('[data-map-node=main]').dataset.linked === 'true'")
        with closing(hub.engine.connect()) as db:
            assert db.execute("UPDATE activities SET expires=? WHERE run_id=? AND seat=1 AND role='planner'", (time.time() - 1, run)).rowcount == 1
        await cdp.until("document.querySelector('g.constellation[data-branch=\"1\"]').dataset.linked !== 'true'")
        await cdp.call('Emulation.setEmulatedMedia', {'features': []})
        assert live.call('read', run_id=run, after=0)['next_cursor'] == activity_baseline, 'activity reports should not add timeline events'
        votes = [live.post(run, 'proposal', f'{seat}번 좌석 제안 <b>문자 그대로</b>', seat=seat) for seat in range(1, 5)]
        rebuttals = [live.post(run, 'rebuttal', f'{seat}번 좌석 반론', seat=seat, refs=[votes[seat % 4]]) for seat in range(1, 5)]
        live.post(run, 'spec', '상호 반론에 근거한 검산 명세', refs=rebuttals)
        tasks = await live.build(run, cdp, screenshots)
        await cdp.until("document.querySelector('#workflow-steps [aria-current=step]')?.textContent === 'Builder' && document.querySelector('#next-action').textContent.includes('Claude Code') && document.querySelector('#tasks').textContent.includes('독립 검산 자료')")
        assert await cdp.evaluate("document.querySelector('#tasks').textContent.includes('CSV 집계 구현') && document.querySelector('#tasks').textContent.includes('상위 작업')")
        assert await cdp.evaluate(f"document.querySelector('#event-{other_event}') === null")
        assert await cdp.evaluate(f"document.querySelector('#event-{votes[0]}').textContent.includes('<b>문자 그대로</b>') && !document.querySelector('#event-{votes[0]} b')")
        assert await cdp.evaluate(f"document.querySelector('#map-context').textContent.includes('실행 #{run}')")
        assert LIVE_TOPIC in (await cdp.map_select('main'))['body']
        assert await cdp.evaluate("document.querySelectorAll('.task-star').length === 2")
        assert await cdp.evaluate("document.querySelector('#map-provider-control').hidden")
        await cdp.map_metrics('4/4', '0/2', '0/4')
        child_assignment = next(entry['id'] for entry in live.call('read', run_id=run, after=0)['events']
                                if entry['kind'] == 'delegate' and entry['body'].get('task_id') == tasks[0][0])
        parent_work = await cdp.map_select('2')
        assert PARENT_TASK in parent_work['list'] and 'Codex' in parent_work['list']
        assert f'작업 #{tasks[0][0]} {CHILD_TASK}' not in parent_work['list']
        await cdp.call('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        child_work = await cdp.map_select('3', 'Enter')
        assert '3번 Gemini' in child_work['name'] and CHILD_TASK in child_work['list'] and 'Claude Code' in child_work['list']
        assert all(piece in child_work['list'] for piece in (f'#{tasks[0][0]}', f'#{tasks[1][0]}', 'fixtures/intake.csv'))
        assert await cdp.evaluate("document.querySelector('#agent-map [data-map-node=\"3\"]').dataset.state === 'active' && document.querySelector('#agent-map [data-map-edge=\"3\"]').dataset.state === 'active'")
        await cdp.map_centered('3')
        assert await cdp.evaluate("document.querySelector('#agent-map').dataset.cameraMoving === 'false'")
        await cdp.evaluate('window.scrollTo(0, 0)')
        await cdp.screenshot(screenshots, 'approved-live-zoomed.png')
        await cdp.press('Escape')
        await cdp.map_default_camera()
        assert await cdp.evaluate("document.activeElement.dataset.mapNode === '3'")
        await cdp.map_zoom_controls()

        assert await cdp.evaluate("[...document.querySelector('#map-provider').options].map(option=>option.value)") == ['all', 'gemini', 'codex', 'claude']
        claude_work = await cdp.map_provider('claude')
        assert CHILD_TASK in claude_work and f'기록 #{child_assignment} ·' in claude_work and f'기록 #{rebuttals[2]} ·' not in claude_work
        assert await cdp.evaluate(f"document.querySelector('#map-detail-list a[href=\"#event-{child_assignment}\"]')?.textContent === '전체 기록 보기'")
        await cdp.map_select('2')
        assert await cdp.evaluate("document.querySelector('#map-provider').value === 'all'")
        codex_work = await cdp.map_provider('codex')
        assert PARENT_TASK in codex_work and f'기록 #{child_assignment} ·' in codex_work and f'기록 #{rebuttals[1]} ·' not in codex_work
        await cdp.map_select('3')
        assert await cdp.evaluate("document.querySelector('#map-provider').value === 'all'")
        gemini_work = await cdp.map_provider('gemini')
        assert '3번 좌석 반론' in gemini_work and CHILD_TASK not in gemini_work
        reference = rebuttals[2]
        source = f'#map-detail-list a[href="#event-{reference}"]'
        assert await cdp.evaluate(f"document.querySelector({json.dumps(source)}).textContent === '전체 기록 보기'")
        assert not await cdp.evaluate(f"document.querySelector('#event-{reference} details').open")
        await cdp.evaluate(f"window.qaSourceLink = document.querySelector({json.dumps(source)}); window.qaSourceLink.focus()")
        child_id, child_lease, _, child_actor = tasks[0]
        renewal = live.call('renew', run_id=run, task_id=child_id, lease=child_lease, **child_actor)['event_id']
        await cdp.until(f"document.querySelector('#event-{renewal}') !== null")
        assert await cdp.evaluate("document.querySelector('#map-provider').value === 'gemini' && document.activeElement === window.qaSourceLink && window.qaSourceLink.isConnected")
        assert CHILD_TASK not in await cdp.evaluate("document.querySelector('#map-detail-list').textContent")
        await cdp.press('Enter')
        await cdp.until(f"document.querySelector('#room-view').dataset.view === 'activity' && document.activeElement.id === 'event-{reference}' && document.querySelector('#timeline-filter').value === 'all'")
        assert await cdp.evaluate(f"document.querySelector('#event-{reference} details').open")
        assert await cdp.evaluate(f"{{const bounds = document.querySelector('#event-{reference}').getBoundingClientRect(); bounds.bottom > 0 && bounds.top < innerHeight;}}")
        await cdp.room_tab('map')
        assert await cdp.evaluate("document.querySelector('#map-provider').value === 'gemini'")
        await cdp.map_provider('all')

        await cdp.call('Emulation.setEmulatedMedia', {'features': []})
        await cdp.room_tab('activity')
        assert await cdp.evaluate(f"document.querySelector('#topic-heading').textContent === {json.dumps(LIVE_TOPIC)}")
        await cdp.filter('discussion', ('start', 'proposal', 'rebuttal', 'spec'))
        await cdp.evaluate(f"document.querySelector('#event-{rebuttals[0]} a[href=\"#event-{votes[1]}\"]').click()")
        assert await cdp.evaluate(f"document.activeElement.id === 'event-{votes[1]}' && document.querySelector('#timeline-filter').value === 'all'")
        await cdp.filter('work', ('delegate', 'claim', 'renew', 'submit', 'revise'))
        await cdp.evaluate('window.scrollTo(0, 0)')
        await cdp.viewport(1440, 960)
        assert await cdp.evaluate("document.querySelector('.details-rail').getBoundingClientRect().left >= document.querySelector('.conversation').getBoundingClientRect().right - 1")
        await cdp.room_tab('map')
        assert await cdp.evaluate(f"document.querySelector('#map-context').textContent.includes('실행 #{run}') && document.querySelector('#agent-map [data-map-node=\"3\"]').getAttribute('aria-pressed') === 'true'")
        assert CHILD_TASK in (await cdp.map_select('3'))['list']
        assert CHILD_TASK in await cdp.map_provider('claude')
        await cdp.map_fit()
        await cdp.screenshot(screenshots, 'approved-live-work.png')
        await cdp.viewport(390, 844, mobile=True)
        await cdp.map_on_mobile()
        await cdp.constellation()
        assert CHILD_TASK in (await cdp.map_select('3', ' '))['list']
        await cdp.map_fit()
        await cdp.evaluate("document.querySelector('#agent-map').scrollIntoView({block:'start'})")
        await cdp.screenshot(screenshots, 'approved-mobile-390.png')
        await cdp.evaluate("document.querySelector('#smoke-detail').scrollIntoView({block:'center', behavior:'instant'})")
        assert await cdp.evaluate("{const r=document.querySelector('#smoke-detail').getBoundingClientRect(); r.top >= 0 && r.bottom <= innerHeight && r.width > 0;}")
        await cdp.smoke_detail()
        await cdp.screenshot(screenshots, 'approved-mobile-detail.png')
        await cdp.room_tab('activity')
        # The mobile workspace tabs now lead to the activity and then its details.
        assert await cdp.evaluate("document.querySelector('.run-overview').getBoundingClientRect().bottom <= document.querySelector('.conversation').getBoundingClientRect().top + 1 && document.querySelector('.conversation').getBoundingClientRect().bottom <= document.querySelector('.details-rail').getBoundingClientRect().top + 1")
        await cdp.evaluate('window.scrollTo(0, 0)')
        await cdp.viewport(1440, 960)

        artifact = live.candidate(run, tasks)
        await cdp.until("[...document.querySelectorAll('.task-star')].length === 2 && [...document.querySelectorAll('.task-star')].every(e=>e.dataset.status === 'done')")
        await cdp.until("document.querySelector('#workflow-steps [aria-current=step]')?.textContent === 'Reviewer' && document.querySelector('#next-action').textContent.includes('독립 검토')")
        reviewer1 = {'seat': 1, 'role': 'reviewer', 'agent_provider': 'codex'}
        reviewer2 = {'seat': 4, 'role': 'reviewer', 'agent_provider': 'claude'}
        first = live.post(run, 'review', 'Codex는 동일 후보 해시를 확인했습니다', artifact=artifact, verdict='approve', **reviewer1)
        second = live.post(run, 'review', 'Claude는 동일 후보 시험을 확인했습니다', artifact=artifact, verdict='approve', **reviewer2)
        reply1 = live.post(run, 'reply', 'Codex는 상대 검토를 확인했습니다', artifact=artifact, refs=[second], **reviewer1)
        reply2 = live.post(run, 'reply', 'Claude는 상대 검토를 확인했습니다', artifact=artifact, refs=[first], **reviewer2)
        await cdp.until("document.querySelector('#workflow-steps [aria-current=step]')?.textContent === 'Reviewer' && document.querySelector('#next-action').textContent.includes('2/2')")
        await cdp.map_metrics('4/4', '2/2', '4/4')
        assert await cdp.evaluate(f"document.querySelector('#reviews').textContent.includes('{artifact}') && document.querySelector('#reviews').textContent.includes('1회차')")
        await cdp.filter('review', ('candidate', 'review', 'reply', 'decide', 'stop', 'cancel'))
        await cdp.evaluate(f"document.querySelector('#event-{reply1} a[href=\"#event-{second}\"]').click()")
        assert await cdp.evaluate(f"document.activeElement.id === 'event-{second}' && document.querySelector('#timeline-filter').value === 'all'")
        live.call('decide', run_id=run, artifact=artifact, refs=[first, second, reply1, reply2], verdict='accepted',
                  sentences=[f'채택 결정을 검증한 {i}번 문장입니다.' for i in range(1, 16)])
        await cdp.until("document.querySelector('#workflow-steps [aria-current=step]')?.textContent === 'Tester'")
        tester = {'seat': 1, 'role': 'tester', 'agent_provider': 'codex'}
        receipt = live.call('verify', run_id=run, artifact=artifact, **tester)
        live.call('test_report', run_id=run, artifact=artifact, evidence=receipt['evidence'], passed=True,
                  sentences=[f'시험 결과를 대조한 {i}번 근거입니다.' for i in range(1, 16)], **tester)
        await cdp.until("document.querySelector('#workflow-steps [aria-current=step]')?.textContent === 'Docs'")
        live.call('docs_publish', run_id=run, artifact=artifact, role='docs', agent_provider='claude',
                  markdown='CSV 집계 명령과 테스트 결과를 확인하세요.')
        synced = sync_once(hub.db_path, run)
        assert synced['state'] == 'synced' and synced['merge_commit'] == synced['remote_oid'], synced
        await cdp.until("document.querySelector('#git-status').textContent.includes('원격 동기화 확인')")
        release_path = f'/api/releases/{run}/{artifact}.zip'
        await cdp.until(f"document.querySelector('#artifact a[href=\"{release_path}\"]') !== null")
        assert await cdp.evaluate(api_status_expr(release_path)) == 200
        await cdp.room_tab('map')
        assert await cdp.evaluate("document.querySelector('#map-provider').value === 'claude'")
        await cdp.evaluate(f"document.querySelector('#runs [data-run=\"{other_run}\"]').click()")
        await cdp.until(f"document.querySelector('#event-{other_event}') !== null && document.querySelector('#event-{first}') === null")
        await cdp.room_tab('map')
        assert await cdp.evaluate(f"document.querySelector('#map-context').textContent.includes('실행 #{other_run}')")
        await cdp.map_default_camera()
        assert await cdp.evaluate("document.querySelector('#agent-map [data-map-node=main]').getAttribute('aria-pressed') === 'true'")
        assert await cdp.evaluate("document.querySelector('#map-provider-control').hidden && document.querySelector('#map-provider').value === 'all'")
        other_work = await cdp.map_select('3')
        assert CHILD_TASK not in other_work['list'] and PARENT_TASK not in other_work['list'] and other_work != example_review
        await cdp.map_metrics('1/4', '—', '0/4')
        assert await cdp.evaluate("document.querySelectorAll('.task-star').length === 0")
        assert await cdp.evaluate("[...document.querySelectorAll('#agent-map [data-map-edge]')].every(e=>e.dataset.state === 'idle')")
        assert not await cdp.evaluate(f"document.querySelector('#artifact a[href=\"{release_path}\"]') !== null")
        await cdp.evaluate(f"document.querySelector('#runs [data-run=\"{run}\"]').click()")
        await cdp.until(f"document.querySelector('#event-{first}') !== null && document.querySelector('#event-{other_event}') === null")
        assert CHILD_TASK in (await cdp.map_select('3'))['list']
        assert CHILD_TASK in await cdp.map_provider('claude')
        # The accepted run is closed: builders show done, their stars are recalled and no branch stays lit.
        assert await cdp.evaluate("document.querySelector('#agent-map [data-map-node=\"3\"]').dataset.state === 'done' && document.querySelector('#agent-map [data-map-edge=\"3\"]').dataset.state === 'idle'")
        await cdp.until("document.querySelectorAll('.task-star').length === 0")
        post_json(port, '/api/call/runner_presence', {'run_id': run, 'state': 'running'}, bridge['token'])
        await cdp.until("document.querySelector('#seats').textContent.includes('Planner 러너 · 종료')")

        hub.auth.revoke(1, hub.engine.revoke)
        await cdp.until("!document.querySelector('#join-view').hidden && document.querySelector('#join-status').textContent.includes('철회')", timeout=12)
        response = await cdp.evaluate(api_status_expr('/api/call/read', {'run_id': run}))
        assert response == 401, f'revoked status: {response}'
        assert await cdp.evaluate(api_status_expr(release_path)) == 401
        assert not await cdp.evaluate(f'document.body.innerText.includes({json.dumps(LIVE_TOPIC)})')
        for name in (JOIN_NAME, UPDATED_NAME):
            assert not await cdp.evaluate(f"document.body.textContent.includes({json.dumps(name)})")
        assert await cdp.evaluate("document.querySelector('#profile-name').value === ''")
        await cdp.map_shape('public-map-slot')
        await cdp.map_default_camera()
        assert await cdp.evaluate("document.querySelector('#live-map-slot #agent-map') === null && document.querySelector('#map-context').textContent.includes('공개 예시')")
        assert await cdp.evaluate("document.querySelector('#map-provider-control').hidden && document.querySelector('#map-provider').value === 'all'")
        assert await cdp.map_select('3') == example_review
        await cdp.map_metrics('4/4', '2/4', '0/4')

        # A host signs in without consuming a team seat, even after a team session was revoked.
        await cdp.evaluate("document.querySelector('#admin-entry').open=true")
        await cdp.evaluate("document.querySelector('#admin-code').value=" + json.dumps(hub.auth.admin_code()) +
                           "; document.querySelector('#admin-form').requestSubmit()")
        host_view = "!document.querySelector('#room-view').hidden && document.querySelector('#connection').textContent.includes('호스트 관리자')"
        await cdp.until(host_view)
        await cdp.map_shape('live-map-slot')
        assert await cdp.evaluate("document.querySelector('#mobile-connect').open")
        # The host panel shows only the two member addresses, the invite, seat disconnect and run hiding.
        for gone in ('#team-https', '#team-origin', '#team-lan-refresh', '#team-lan-setup', '#host-main'):
            assert await cdp.evaluate(f"!document.querySelector('{gone}')")
        assert await cdp.evaluate("document.querySelectorAll('#host-revoke-seat option').length === 11")
        assert await cdp.evaluate("document.querySelector('#host-stop-submit') !== null && document.querySelector('#host-stop-run') !== null")
        assert await cdp.evaluate("document.querySelector('#team-lan-url').dataset.missing === 'true' && document.querySelector('#team-lan-copy').disabled")
        team_origin = 'https://203.0.113.25:9443'
        lan_origin = 'http://192.168.9.9:7410'
        now = time.time()
        with closing(sqlite3.connect(hub.db_path)) as conn, conn:
            save_team_origin(conn, team_origin)
            conn.execute("CREATE TABLE host_instances(port INTEGER PRIMARY KEY, instance TEXT, pid INTEGER, started REAL, stopping INTEGER)")
            conn.execute("INSERT INTO host_instances VALUES(7410,'fixture',1234,?,0)", (now - 1,))
            publish_lan(conn, lan_origin, 1234, now)
        await cdp.evaluate("document.querySelector('#mobile-connect').open = false")
        await cdp.evaluate("document.querySelector('#mobile-connect').open = true")
        await cdp.until("document.querySelector('#team-lan-url').getAttribute('href') === " + json.dumps(lan_origin) +
                        " && document.querySelector('#mobile-room-url').getAttribute('href') === " + json.dumps(team_origin))
        await cdp.evaluate("""Object.defineProperty(navigator.clipboard, 'writeText', {
            value: async (text) => { window.copiedLanAddress = text; }
        }); document.querySelector('#team-lan-copy').click()""")
        assert await cdp.evaluate("window.copiedLanAddress === " + json.dumps(lan_origin))
        await cdp.until("document.querySelector('#team-lan-copy-status').textContent.includes('복사했습니다')")
        assert await cdp.evaluate("document.querySelector('#bridge-panel').hidden")
        assert await cdp.evaluate("document.querySelector('#profile-panel').hidden")
        assert await cdp.evaluate(api_status_expr(release_path)) == 200
        await cdp.call('Page.reload')
        await cdp.until(host_view)
        await cdp.evaluate("document.querySelector('#compose-panel').open=true; document.querySelector('#topic').value='관리자 시작 확인'; document.querySelector('#start-form button[type=submit]').click()")
        await cdp.until("document.querySelector('#topic-heading').textContent === '관리자 시작 확인'")
        assert CHILD_TASK not in (await cdp.map_select('3'))['list']
        # The host's topic is a direct request: one request so far out of the three seats still filled (seat 1 left), two report kinds to come.
        await cdp.map_metrics('1/3', '—', '0/2')
        await cdp.map_motion('1', 'unknown', '활동 미확인')
        admin_run = next(r['id'] for r in live.call('read')['runs'] if r['topic'] == '관리자 시작 확인')
        # In a direct run the central Main Agent (seat 0) is the one that asks the host.
        qid = live.call('ask', seat=0, role='main', agent_provider='claude', run_id=admin_run,
                        text='집계 기준을 선택해 주세요.')['question_id']
        await cdp.until("!document.querySelector('#answer-form').hidden && document.querySelector('#room-questions').textContent.includes('집계 기준')")
        await cdp.evaluate("document.querySelector('#answer-text').value='구역별로 집계하세요.'; document.querySelector('#answer-form').requestSubmit()")
        await cdp.until("document.querySelector('#answer-form').hidden && document.querySelector('#room-questions').textContent.includes('운영자 답변 · 구역별로 집계하세요.')")
        job = live.call('runner_next', seat=0, role='main', agent_provider='claude', run_id=admin_run)
        assert job['runnable'] and job['context']['question']['id'] == qid
        with hub.auth.transaction() as conn:
            assert not conn.execute("SELECT 1 FROM seats WHERE seat=1 AND active=1").fetchone()
        await cdp.call('Network.clearBrowserCookies')
        await cdp.call('Page.navigate', {'url': 'about:blank'})
        await cdp.call('Page.navigate', {'url': f'http://127.0.0.1:{port}/#admin={hub.auth.admin_code()}'})
        await cdp.until(host_view)
        await cdp.map_shape('live-map-slot')
        assert await cdp.evaluate("!location.hash && !document.querySelector('#admin-code').value")

        # One host-preapproved invite admits a new browser without the six-digit exchange.
        await cdp.evaluate("document.querySelector('#mobile-connect').open = true; "
                           "document.querySelector('#host-invite-issue').click(); "
                           "document.querySelector('#host-invite-issue').click()")
        await cdp.until("!document.querySelector('#host-invite-result').hidden && document.querySelector('#host-invite-code').value")
        assert cdp.api_requests.count('host-invite') == 1
        host_invite = await cdp.evaluate("document.querySelector('#host-invite-code').value")
        assert await cdp.evaluate("document.querySelector('#host-invite-code').readOnly")
        assert await cdp.evaluate("document.querySelector('#host-invite-status').textContent.includes('20분')")
        hub.auth.admin_entry({'code': hub.auth.admin_code()})
        await cdp.until("!document.querySelector('#join-view').hidden && !document.querySelector('#host-invite-code').value",
                        timeout=12)
        await cdp.call('Network.clearBrowserCookies')
        await cdp.call('Page.reload')
        await cdp.until("!document.querySelector('#join-view').hidden")
        await cdp.evaluate(f"""{{const input = document.querySelector('#invite'); input.value = {json.dumps(host_invite)};
            input.dispatchEvent(new Event('input', {{bubbles:true}})); document.querySelector('#check-seats').click();}}""")
        await cdp.until("!document.querySelector('#join-seat-options').hidden")
        # Seats 2-4 are taken by the test members above, so the new browser takes an empty seat.
        await cdp.evaluate(f"""{{document.querySelector('#join-seat-options input[value="5"]').click();
            const input = document.querySelector('#name'); input.value = {json.dumps(JOIN_NAME)};
            input.dispatchEvent(new Event('input', {{bubbles:true}})); document.querySelector('#join-submit').click();}}""")
        await cdp.until("!document.querySelector('#room-view').hidden && document.querySelector('#connection').textContent.includes('5번')")
        assert not hub.auth.pending()
        assert await cdp.evaluate("document.querySelector('#pairing').hidden && document.querySelector('#mobile-connect').hidden")
        assert not cdp.errors, cdp.errors
        print(f'{version}; free-seat selection/profile rename, map/camera/keyboard, provider filtering/poll/focused source, theme/tab, KPI/live activity/expiry, delegation, revoke, review/ZIP, desktop/390px, local admin, connection recovery, LAN link refresh/copy, HTTPS URL save/validation/clearing and host-preapproved browser invite PASS; console errors 0; HTTP revoke {response}')
        await cdp.call('Browser.close')


async def close_browser(profile):
    portfile = profile / 'DevToolsActivePort'
    if not portfile.exists():
        return
    lines = portfile.read_text().splitlines()
    async with websockets.connect(f'ws://127.0.0.1:{lines[0]}{lines[1]}') as ws:
        await ws.send(json.dumps({'id': 1, 'method': 'Browser.close'}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--screenshots', type=lambda value: Path(value).resolve())
    screenshots = parser.parse_args().screenshots
    if websockets is None:
        parser.error('this browser regression needs the websockets package: python -m pip install websockets')
    if screenshots:
        if screenshots.is_relative_to(Path(__file__).resolve().parents[2]):
            parser.error('screenshot directory must be outside the project workspace')
        screenshots.mkdir(parents=True, exist_ok=True)
    if not EDGE.is_file():
        raise RuntimeError('Edge executable not found')
    with tempfile.TemporaryDirectory(prefix='team-room-ui-qa-') as folder:
        root = Path(folder)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        db = root / 'qa.sqlite3'
        hub = Hub(db, f'http://127.0.0.1:{port}', port, Engine(db), Artifacts(db))
        worker = threading.Thread(target=hub.serve_forever, name='isolated-ui-qa-server')
        worker.start()
        browser = None
        try:
            started = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            browser = subprocess.Popen([str(EDGE), '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', '--user-data-dir=' + str(root / 'edge-profile'), 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(f'Isolated Hub PID {os.getpid()} port {port}; Edge PID {browser.pid} launched {started} from {EDGE}; profile {root / "edge-profile"}', flush=True)
            asyncio.run(scenario(port, hub, browser, root / 'edge-profile', screenshots))
            browser.wait(timeout=15)
            assert browser.returncode == 0, f'Edge exit: {browser.returncode}'
        finally:
            hub.shutdown()
            hub.server_close()
            worker.join(timeout=10)
            if browser is not None and browser.poll() is None:
                try:
                    asyncio.run(close_browser(root / 'edge-profile'))
                    browser.wait(timeout=15)
                except Exception as error:
                    print(f'Edge still running: PID {browser.pid}; graceful close required')
                    raise RuntimeError('test-owned Edge did not close') from error
        assert not worker.is_alive()
    print('Cleanup: isolated Hub, Edge and temporary profile/DB released.')


if __name__ == '__main__':
    main()


