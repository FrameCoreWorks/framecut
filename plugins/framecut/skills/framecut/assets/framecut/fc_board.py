"""Composition stills and complete structural storyboard coverage before video export."""
import json
import os
import shutil
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from fc_captions import ass_filter, cue_end
from fc_core import FrameCutError, atomic_json, confined, event_start, file_hash, fingerprint, identifier, integer, keys, ratio, read_json, require, validate
from fc_jobs import checkpoint
from fc_media import LIBASS_MISSING, ass_events, has_filter
from fc_moves import MOVES, move
from fc_picture import clip_frame, pillow

SINGLE_BOARD = 512
PART_PANELS = 96  # entire rows in either orientation, about eight landscape pages with ordinary labels
MAX_PANELS = 16384  # bound the total number of full-resolution PNGs even across parts


def transition_still(Image, outgoing, incoming, progress, style):
    """One still of a styled transition at progress 0..1. Wipes and slides follow FFmpeg's xfade geometry;
    dips are a linear approximation of its curve (through the colour at the midpoint)."""
    w, h = outgoing.size
    if style in ('dip_black', 'dip_white'):
        colour = Image.new('RGBA', (w, h), '#000000' if style == 'dip_black' else '#FFFFFF')
        return Image.blend(outgoing, colour, min(1, progress*2)) if progress < .5 else Image.blend(colour, incoming, (progress-.5)*2)
    if style.startswith('wipe_'):
        result = outgoing.copy()
        side = style[5:]
        box = {'left': (round(w*(1-progress)), 0, w, h), 'right': (0, 0, round(w*progress), h),
               'up': (0, round(h*(1-progress)), w, h), 'down': (0, 0, w, round(h*progress))}[side]
        if box[2] > box[0] and box[3] > box[1]:
            result.paste(incoming.crop(box), box[:2])
        return result
    if style.startswith('slide_'):
        side = style[6:]
        dx, dy = {'left': (-1, 0), 'right': (1, 0), 'up': (0, -1), 'down': (0, 1)}[side]
        result = Image.new('RGBA', (w, h))
        shift = (round(dx*w*progress), round(dy*h*progress))
        result.paste(outgoing, shift)
        result.paste(incoming, (shift[0]-dx*w, shift[1]-dy*h))
        return result
    return Image.blend(outgoing, incoming, progress)


def picture_layers(project, root, plan, frame, timeout, measure=False, still_cache=None):
    """Decode each visible picture once. For readability also keep the ink masks and what lies under them."""
    Image = pillow()
    seq,d = plan['sequence'],plan['deliverable']
    fps = ratio(seq['fps'])
    integer(frame,'frame',0,seq['duration']-1)
    canvas = Image.new('RGBA',(d['width'],d['height']),seq.get('background','#000000'))
    active = [c for c in seq['clips'] if c['start'] <= frame < c['start']+c['duration']]
    for i,event in enumerate(active):
        picture = clip_frame(root,project['assets'][event['asset']],event,d,fps,frame-event['start'],timeout,still_cache=still_cache)
        overlap = event.get('transition',0)
        if overlap and frame < event['start']+overlap and i:
            style = event.get('transition_style','dissolve')
            if style in MOVES:
                canvas = move(Image,canvas,picture,frame-event['start'],overlap,style).convert('RGBA')
            else:
                canvas = transition_still(Image,canvas,picture,(frame-event['start'])/overlap,style)
        else:
            canvas = picture
    bare, layers = None, {}
    for event in seq.get('overlays',[]):
        start = event_start(event,seq)
        if not start <= frame < start+event['duration']:
            continue
        layer_d = dict(d)
        layer_d['width'] = max(2,round(d['width']*event['rect'][2]/2)*2)
        layer_d['height'] = max(2,round(d['height']*event['rect'][3]/2)*2)
        straight = event.get('alpha') == 'straight'
        picture = clip_frame(root,project['assets'][event['asset']],event,layer_d,fps,frame-start,timeout,straight,still_cache)
        at = round(d['width']*event['rect'][0]), round(d['height']*event['rect'][1])
        if measure and straight:
            if bare is None:
                bare = canvas.copy()
            mask = Image.new('L', canvas.size)
            mask.paste(picture.getchannel('A'), at)
            layers[event['id']] = mask
        elif bare is not None:
            bare.alpha_composite(picture, at)
        canvas.alpha_composite(picture, at)
    picture = canvas.convert('RGB')
    return picture, layers, bare.convert('RGB') if bare is not None else picture


def add_writing(root, plan, frame, timeout, pictures):
    """Draw the same instant on one picture or a picture and its black and white controls."""
    from fc_media import ffmpeg
    if not ass_events(plan['ass']):
        return pictures
    require(has_filter('ass'), LIBASS_MISSING, 'missing_capability')
    Image = pillow()
    with tempfile.TemporaryDirectory(prefix='.framecut-type-',dir=root) as tmp:
        directory = Path(tmp)
        for n, picture in enumerate(pictures, 1):
            picture.save(directory/f'picture-{n}.ppm')
        (directory/'captions.ass').write_text(plan['ass'],encoding='utf-8')
        stamp = f'{float(Fraction(frame)/ratio(plan["sequence"]["fps"])):.12f}'
        ffmpeg(['-i','picture-%d.ppm','-vf',f'settb=AVTB,setpts={stamp}/TB,{ass_filter(directory)},format=rgb24',
                '-fps_mode','passthrough','-frames:v',str(len(pictures)),'-threads','1','composite-%d.ppm'],timeout,directory)
        result = []
        for n in range(1, len(pictures) + 1):
            with Image.open(directory/f'composite-{n}.ppm') as output:
                result.append(output.copy())
        return result


def composed_frame(project, root, plan, frame, timeout=600, still_cache=None):
    picture, _, _ = picture_layers(project, root, plan, frame, timeout, still_cache=still_cache)
    return add_writing(root, plan, frame, timeout, [picture])[0]


def preview_frame(project, root, deliverable_id, frame, out_relative, timeout=600):
    from fc_render import compile_project
    plan = compile_project(project,root,deliverable_id)
    output = confined(root,out_relative)
    require(output.suffix.lower()=='.png' and not output.exists(),'Use a new PNG output path')
    output.parent.mkdir(parents=True,exist_ok=True)
    image = composed_frame(project,root,plan,frame,timeout)
    with tempfile.TemporaryDirectory(prefix='.framecut-preview-',dir=output.parent) as tmp:
        candidate = Path(tmp)/'frame.png'
        image.save(candidate)
        checkpoint('publishing-preview')
        validate(project, root, True)
        os.link(candidate,output)
    return {'status':'preview_frame','path':out_relative,'frame':frame,'deliverable':deliverable_id,
            'project_revision':project['revision'],'project_hash':fingerprint(project),'sha256':file_hash(output),
            'warnings':plan['warnings'],'review':'Composition still; motion and audio are not reviewed by a still.'}


def panel_plan(plan, extra=None):
    seq = plan['sequence']
    points = {0:{'opening'},seq['duration']-1:{'ending'}}
    coverage = {}
    def add(n,label):
        if 0 <= n < seq['duration']:
            points.setdefault(n,set()).add(label)
    for lane in ('clips','overlays','texts','audio'):
        for event in seq.get(lane,[]):
            start,end = event_start(event,seq),event_start(event,seq)+event['duration']
            frames = [start,(start+end-1)//2,end-1]
            coverage[event['id']] = {'lane':lane,'interval':[start,end],'frames':frames}
            for n in frames: add(n,lane+':'+event['id'])
            for n in (start-1,end): add(n,'boundary:'+event['id'])
            for track in event.get('keyframes',{}).values():
                for key in track:
                    local = key['frame']-event.get('keyframe_offset',0)
                    if 0 <= local < event['duration']: add(start+local,'keyframe:'+event['id'])
            for key in event.get('speed_curve',[]): add(start+key['frame'],'speed:'+event['id'])
            for track in plan['deliverable'].get('framing',{}).get(event['id'],{}).get('keyframes',{}).values():
                for key in track:
                    local = key['frame']-event.get('keyframe_offset',0)
                    if 0 <= local < event['duration']: add(start+local,'framing:'+event['id'])
            if event.get('transition'):
                add(start+event['transition']//2,'transition:'+event['id'])
                add(start+event['transition']-1,'transition:'+event['id'])
    captions = plan['captions']['groups'] if seq.get('captions', {}).get('enabled') and plan['deliverable'].get('captions', True) else []
    for group in captions:
        add(group[0]['start'],'caption'); add(cue_end(group)-1,'caption')
    require(extra is None or isinstance(extra,list),'Panels must be a list')
    notes = {}
    for panel in extra or []:
        keys(panel,('frame','id','action','camera','audio','super'),('frame','id'))
        frame = integer(panel['frame'],'panel frame',0,seq['duration']-1)
        identifier(panel['id'])
        require(frame not in notes,'Duplicate authored panel frame')
        notes[frame] = panel
        add(frame,'authored:'+panel['id'])
    require(len(points) <= MAX_PANELS, f'Board exceeds {MAX_PANELS} structural moments. Split the work into reviewed sequences.', 'resource_limit')
    panels = []
    for frame,reasons in sorted(points.items()):
        text = [e['text'] for e in seq.get('texts',[]) if event_start(e,seq)<=frame<event_start(e,seq)+e['duration']]
        text += [' '.join(w['text'] for w in g) for g in captions if g[0]['start']<=frame<cue_end(g)]
        panels.append({'id':f'p-{frame:08d}','frame':frame,'reasons':sorted(reasons),'super':' | '.join(text),**notes.get(frame,{})})
    require(len({p['id'] for p in panels})==len(panels),'Duplicate panel ID')
    return panels,coverage


def picture_keys(project, plan, panels):
    """Bind each picture to its visible layers in draw order. Notes, review status and other shots can change."""
    from fc_effects import catalogue_info
    from fc_media import analysis_tools
    seq, delivery = plan['sequence'], plan['deliverable']
    fonts = {}
    if ass_events(plan['ass']):
        from fc_captions import FONTS, bundled_font, missing_glyphs
        name = seq.get('captions', {}).get('font', 'DejaVu Sans')
        path = bundled_font(name)
        if not path or not has_filter('ass'):
            return {}
        try:
            from PIL import ImageFont
            font = ImageFont.truetype(str(path), 40)
        except (ImportError, OSError):
            return {}
        text = ''.join(w['text'] for w in plan['captions']['words']) + ''.join(t['text'] for t in seq.get('texts', []))
        if font.getname()[0].casefold() != name.casefold() or missing_glyphs(font, text):
            return {}  # A host font or an unknown fallback can change outside the project.
        fonts = {str(f.relative_to(FONTS)): file_hash(f) for f in FONTS.glob('*/*.ttf')}
    try:
        tools = analysis_tools()
    except FrameCutError as error:
        if error.code != 'missing_capability':
            raise
        return {}  # Tool identity is optional, so a missing version probe must not block a fresh board.
    code = {p.name: file_hash(p) for p in Path(__file__).parent.glob('*.py')}
    common = fingerprint([tools, code, catalogue_info()['catalogue_hash'], fonts, plan['ass'], seq['fps'],
                          seq.get('background'), {k: v for k, v in delivery.items() if k != 'framing'}])
    layers = []
    for lane in ('clips', 'overlays'):
        for event in seq.get(lane, []):
            start = event_start(event, seq)
            asset = project['assets'][event['asset']]
            framing = delivery.get('framing', {}).get(event['id'])
            key = fingerprint([lane, event, start, framing, asset['kind'], asset['path'], asset['sha256'], asset['probe'], asset.get('camera')])
            layers.append((start, start + event['duration'], key))
    return {f: fingerprint([common, f, [key for a, b, key in layers if a <= f < b]]) for f in (p['frame'] for p in panels)}


def copy_panel(previous, receipt, name, key, target):
    """Only read a panel under its current expected name. Verify the bytes in the new board, too."""
    digest = receipt['files'].get(name)
    if not key or not digest or receipt['picture_proofs'].get(name) != fingerprint([key, digest]):
        return False
    source = confined(previous, name)
    if not source.is_file() or file_hash(source) != digest:
        return False
    shutil.copyfile(source, target)
    return file_hash(target) == digest


def storyboard(project, root, deliverable_id, out_relative, panels=None, timeout=600, reuse=None):
    from fc_render import compile_project
    from fc_media import run
    plan = compile_project(project,root,deliverable_id)
    entries,coverage = panel_plan(plan,panels)
    output = confined(root,out_relative)
    require(not output.exists(),'Storyboard output exists; choose a new board revision')
    previous = None
    if reuse is not None:
        previous = confined(root, reuse)
        prior = read_json(confined(previous, 'receipt.json', True))
        require(isinstance(prior, dict) and prior.get('project_id') == project['id'] and isinstance(prior.get('files'), dict)
                and isinstance(prior.get('picture_proofs'), dict), 'Expected a board with picture proofs from this project. Omit --reuse for a fresh board.')
    identities = picture_keys(project, plan, entries)
    proofs, reused = {}, 0
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.framecut-board-',dir=output.parent) as tmp:
        directory=Path(tmp); (directory/'frames').mkdir()
        still_cache = {}
        for i,panel in enumerate(entries):
            checkpoint('storyboard',frame=i,total=len(entries),force=True,unit='panels')
            panel['image']=f'frames/{panel["id"]}.png'
            path, key = directory/panel['image'], identities.get(panel['frame'])
            if previous and copy_panel(previous, prior, panel['image'], key, path):
                reused += 1
            else:
                composed_frame(project,root,plan,panel['frame'],timeout,still_cache).save(path)
            panel['sha256']=file_hash(path)
            if key:
                proofs[panel['image']] = fingerprint([key, panel['sha256']])
            panel['time']=f'{float(Fraction(panel["frame"])/ratio(plan["sequence"]["fps"])):.3f}s'
        d=plan['deliverable']
        # Board layout comes from the bundled board composer (assets/board/board_compose.py).
        ratios={'16:9':16/9,'9:16':9/16,'1:1':1,'4:5':4/5,'2.39:1':2.39,'4:3':4/3}
        aspect=min(ratios,key=lambda k:abs(ratios[k]-d['width']/d['height']))
        board={'title':project['id']+' storyboard','subtitle':f'Revision {project["revision"]} | {deliverable_id} | for review',
               'frame':aspect,'columns':4 if d['width']>=d['height'] else 6,'page':'A4-landscape','fit':'cover' if abs(ratios[aspect]-d['width']/d['height'])<1e-6 else 'contain',
               'panels':entries,'notes':'All structural moments are represented. Review action, continuity and declared creative beats; stills do not establish motion/audio approval.'}
        atomic_json(directory/'board.json',board)
        script=Path(__file__).resolve().parents[1]/'board/board_compose.py'
        # The composer holds every page until the PDF is complete. Bound each large job without thinning the board.
        size = len(entries) if len(entries) <= SINGLE_BOARD else PART_PANELS
        total = -(-len(entries) // size)
        sheets = []
        for part, start in enumerate(range(0, len(entries), size), 1):
            source = directory/'board.json'
            if total > 1:
                source = directory/f'board-{part:03d}.json'
                atomic_json(source, {**board, 'subtitle': board['subtitle'] + f' | Part {part} of {total}',
                                     'panels': entries[start:start + size]})
            result, _ = run([sys.executable, str(script), str(source), '--out-dir', str(directory/'sheets')], timeout)
            # Keep the composer's reading order (page 10 follows page 9).
            sheets.extend(str(Path(out_relative)/'sheets'/Path(p).name) for p in json.loads(result)['files'])
        receipt={'schema_version':1,'project_id':project['id'],'project_revision':project['revision'],'project_hash':fingerprint(project),
                 'deliverable':deliverable_id,'sequence':plan['sequence']['id'],'coverage':coverage,'panels':entries,
                 'picture_proofs':proofs,
                 'status':'awaiting_user_review','warnings':plan['warnings'],'full_video_rendered':False,
                 'files':{p.relative_to(directory).as_posix():file_hash(p) for p in directory.rglob('*') if p.is_file()}}
        atomic_json(directory/'receipt.json',receipt)
        checkpoint('publishing-storyboard')
        validate(project, root, True)
        require(not output.exists(),'Storyboard output created concurrently')
        os.rename(directory,output)
    return {'status':'storyboard_ready','output':out_relative,'panels':len(entries),'receipt':out_relative+'/receipt.json',
            'sheets':sheets,'reused_panels':reused,
            'acceptance':'awaiting_user_review','project_hash':fingerprint(project)}
