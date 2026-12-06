import json,sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon, Circle
from matplotlib.path import Path
from matplotlib.patches import PathPatch
import numpy as np
d=json.load(open(sys.argv[1]))
fig,axs=plt.subplots(2,3,figsize=(18,12))
regions=[(47,73,59,74),(62,73,110,117.1),(73,87,60,69)]
for row,layer in enumerate([0,2]):
 for col,(left,right,top,bottom) in enumerate(regions):
    ax=axs[row,col]
    ax.set_facecolor('#20252b')
    for z in d['zones']:
        if z['layer']!=layer: continue
        paths=[Path(np.array(r+[r[0]])) for r in [z['outer']]+z['holes'] if r]
        if paths: ax.add_patch(PathPatch(Path.make_compound_path(*paths),fc='#345b45' if layer==0 else '#304b72',ec='none'))
    for t in d['tracks']:
        x,y=t['start']; x2,y2=t['end']
        if t['via']:
            ax.add_patch(Circle((x,y),t['width']/2,fc='#bdab52',ec='none'))
        elif t['layer']==layer:
            ax.plot([x,x2],[y,y2],color='#ed6868' if layer==0 else '#6d9eea',lw=t['width']*13,solid_capstyle='round')
    for p in d['pads']:
        x,y=p['pos']; w,h=p['size']
        if not(left-2<x<right+2 and top-2<y<bottom+2): continue
        if p['hole']==[0,0] and layer==2: continue
        a=np.radians(p['angle']); r=np.array([[np.cos(a),np.sin(a)],[-np.sin(a),np.cos(a)]])
        pts=np.array([[-w/2,-h/2],[w/2,-h/2],[w/2,h/2],[-w/2,h/2]])@r.T+[x,y]
        ax.add_patch(Polygon(pts,fc='#d9ba53' if p['net']!='/GND' else '#55d98a',ec='none'))
        if p['hole']!=[0,0]: ax.add_patch(Circle((x,y),p['hole'][0]/2,fc='#20252b'))
        ax.text(x,y-.25,p['ref']+'.'+p['number']+'\n'+p['net'],ha='center',va='bottom',fontsize=5,color='white')
    ax.set_xlim(left,right); ax.set_ylim(bottom,top); ax.set_aspect('equal'); ax.grid(alpha=.2)
    ax.set_title(('Front' if layer==0 else 'Back')+f' region {col+1}')
fig.tight_layout(); fig.savefig(sys.argv[2],dpi=160)
