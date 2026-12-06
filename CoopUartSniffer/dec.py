import struct,glob,collections
STD=[1200,2400,4800,9600,14400,19200,38400,57600,115200]
def load(n):
    b=open(n,'rb').read(); cnt,ts=struct.unpack('<II',b[:8]); sl=[b[8],b[9]]
    E=[struct.unpack('<IBBH',b[11+8*i:19+8*i])[:3] for i in range(cnt)]
    return ts,sl,E
def dec(ts,sl,E,ch,baud=None):
    ev=[(t,l) for t,c,l in E if c==ch]
    if not ev: return None,[],[]
    pulses=[ev[i+1][0]-ev[i][0] for i in range(len(ev)-1)]
    mp=min([p for p in pulses if p>=2] or [0])
    if baud is None and mp:
        raw=1e6/mp; baud=min(STD,key=lambda b:abs(b-raw)/b)
    if not baud: return None,ev,[]
    bt=1e6/baud
    def lvl(t):
        l=sl[ch]
        for tt,ll in ev:
            if tt<=t: l=ll
            else: break
        return l
    out=[];last=0
    for t0,l in ev:
        if t0<last or l==1: continue
        v=sum((lvl(t0+(1.5+b)*bt)<<b) for b in range(8)); fe=lvl(t0+9.5*bt)!=1
        out.append(((t0-ts)/1000,v,fe)); last=t0+9*bt
    return baud,ev,out,
for n in sorted(glob.glob('cap*.bin'),key=lambda s:int(s[3:-4])):
    ts,sl,E=load(n)
    print('=====',n,'edges',len(E),'start lvls',sl)
    for ch,name in ((0,'TX(main->drive)'),(1,'RX(drive->main)')):
        r=dec(ts,sl,E,ch)
        baud,ev,out=r[0],r[1],r[2]
        if not ev: print(' ',name,'no edges'); continue
        span=(ev[-1][0]-ev[0][0])/1000
        print(f'  {name}: {len(ev)} edges, first {(ev[0][0]-ts)/1000:.1f} ms, span {span:.1f} ms, baud~{baud}')
        if out:
            groups=[];g=[]
            for t,v,fe in out:
                if g and t-g[-1][0]>3: groups.append(g); g=[]
                g.append((t,v,fe))
            groups.append(g)
            for g in groups[:12]:
                print(f'    {g[0][0]:9.1f} ms: '+' '.join(f'{v:02X}{"!" if fe else ""}' for _,v,fe in g))
            if len(groups)>12: print('    ...',len(groups),'groups')
