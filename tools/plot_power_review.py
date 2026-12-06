from pathlib import Path
import json
import sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, Circle
from matplotlib.lines import Line2D

ROOT=Path(__file__).resolve().parent.parent
datafile=Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'routing_review/power_review_geometry.json'
output=Path(sys.argv[2]) if len(sys.argv)>2 else ROOT/'routing_review/power_trace_review.png'
d=json.loads(datafile.read_text())
fig,axes=plt.subplots(1,2,figsize=(16,9))
groups={
 '/PACK_PLUS':('#e89b28','Battery input: 2.50 mm on both layers'),
 '/VBAT':('#da623c','Fused battery: 2.40 mm on both layers'),
 '/BOOST_IN':('#aa4dad','Boost input: 2.40 mm on both layers'),
 '/VM12_RAW':('#4f8cb8','Boost output: 1.00 mm'),
 '/VM12':('#bc2929','12 V motor feeds: 1.00 mm'),
}
for row,layer in enumerate([0,2]):
 ax=axes[row]
 ax.set_facecolor('#f4f6f7')
 for t in d['tracks']:
  if t['via'] or t['layer']!=layer: continue
  x,y=t['start']; x2,y2=t['end']
  net=t['net']
  color=groups.get(net,('#c6cbd0',''))[0]
  if net=='/GND' and t['width']>=2.8:color='#233b91'
  if net.startswith('/L_'): color='#e22979'
  if net.startswith('/R_'): color='#00968a'
  lw=max(.45,t['width']*3) if color!='#c6cbd0' else .45
  ax.plot([x,x2],[y,y2],color=color,lw=lw,solid_capstyle='round',zorder=2 if color!='#c6cbd0' else 1)
 for pad in d['pads']:
  if pad['hole']==[0,0] and layer==2: continue
  x,y=pad['pos']
  ax.add_patch(Circle((x,y),.38,fc='#666',ec='none',zorder=3))
  if pad['ref'] in {'BT1','J1','F1','F2','A2','A4','A5','Q1'} and pad['net'] in {'/PACK_PLUS','/VM12','/VM12_RAW','/BOOST_IN'}:
   ax.text(x,y-1.2,pad['ref']+'.'+pad['number'],fontsize=6,color='#25313d',ha='center',zorder=4)
 ax.add_patch(Rectangle((5.275,17.1),100,100,fill=False,edgecolor='#334353',lw=1.1))
 ax.set(xlim=(3,108),ylim=(120,15),aspect='equal',title='Front copper' if layer==0 else 'Back copper',xlabel='X (mm)',ylabel='Y (mm)')
 ax.grid(alpha=.15)
handles=[Line2D([0],[0],color=c,lw=3,label=l) for c,l in groups.values()]
handles += [Line2D([0],[0],color='#e22979',lw=3,label='Left motor phases: 1.00 mm'),Line2D([0],[0],color='#00968a',lw=3,label='Right motor phases: 1.00 mm'),Line2D([0],[0],color='#233b91',lw=3,label='Battery return: 2.80 mm + planes')]
fig.legend(handles=handles,loc='lower center',ncol=3,frameon=False,fontsize=10)
fig.suptitle('Power routing review — current saved board',fontsize=17)
fig.text(.5,.91,'35 µm nominal outer copper · Colored paths show existing widths · Pours omitted for clarity',ha='center',color='#52616e')
fig.subplots_adjust(top=.87,bottom=.18,wspace=.22)
fig.savefig(output,dpi=160)
