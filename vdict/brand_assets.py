"""Render crisp Windows icon sizes from the same geometric master."""
from pathlib import Path
import struct
from io import BytesIO

SIZES=(16,20,24,32,40,48,64,128,256)

def render(size):
    from PIL import Image,ImageDraw
    scale=4; n=size*scale
    image=Image.new('RGBA',(n,n));mask=Image.new('L',(n,n));draw=ImageDraw.Draw(mask)
    draw.rounded_rectangle((0,0,n-1,n-1),radius=n*.235,fill=255)
    gradient=Image.new('RGBA',(n,n));pixels=gradient.load()
    for y in range(n):
        t=y/max(1,n-1)
        color=tuple(round(a+(b-a)*t) for a,b in zip((18,155,128),(5,91,82)))+(255,)
        for x in range(n): pixels[x,y]=color
    image.paste(gradient,(0,0),mask)
    d=ImageDraw.Draw(image)
    def box(values): return tuple(round(v*n) for v in values)
    white=(255,255,255,255)
    d.rounded_rectangle(box((.397,.205,.603,.566)),radius=n*.103,fill=white)
    stroke=round(n*(.061 if size<=24 else .052))
    d.arc(box((.292,.326,.708,.716)),0,180,fill=white,width=stroke)
    for x in (.292+stroke/(2*n),.708-stroke/(2*n)):
        r=stroke/2;cy=.521*n
        d.ellipse((x*n-r,cy-r,x*n+r,cy+r),fill=white)
    d.rounded_rectangle(box((.473,.676,.527,.797)),radius=n*.02,fill=white)
    d.rounded_rectangle(box((.383,.777,.617,.831)),radius=n*.027,fill=white)
    if size>=32:
        accent=(133,242,207,255)
        d.rounded_rectangle(box((.735,.295,.78,.45)),radius=n*.022,fill=accent)
        d.rounded_rectangle(box((.815,.335,.86,.41)),radius=n*.022,fill=accent)
    return image.resize((size,size),Image.Resampling.LANCZOS)

def build(root):
    folder=Path(root)/'desktop/assets';folder.mkdir(parents=True,exist_ok=True)
    render(1024).save(folder/'icon.png')
    buffers=[]
    for size in SIZES:
        stream=BytesIO();render(size).save(stream,format='PNG');buffers.append(stream.getvalue())
    offset=6+16*len(SIZES);entries=[]
    for size,data in zip(SIZES,buffers):
        entries.append(struct.pack('<BBBBHHII',size%256,size%256,0,0,1,32,len(data),offset));offset+=len(data)
    (folder/'icon.ico').write_bytes(struct.pack('<HHH',0,1,len(SIZES))+b''.join(entries)+b''.join(buffers))
    return {'png_size':1024,'ico_sizes':SIZES,'output':str(folder)}

if __name__=='__main__':
    import json
    print(json.dumps(build(Path(__file__).resolve().parents[1])))
