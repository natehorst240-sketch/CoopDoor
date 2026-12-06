from pathlib import Path
import json,sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as Patch
from shapely.geometry import Point,LineString
ROOT=Path(__file__).resolve().parent.parent
W=ROOT/'power_routing_review'
d=json.loads((W/'route_geometry.json').read_text())
new=json.loads((W/(sys.argv[1] if len(sys.argv)>1 else 'pre_motor_routes.json')).read_text())
fig,axes=plt.subplots(2,2,figsize=(17,10))
colors={'/VM12':'#ee4848','/L_A1':'#ffad21','/L_A2':'#49bc3a','/L_B1':'#be53ee','/L_B2':'#42bac7','/PACK_PLUS':'#bd5719'}
for li,layer in enumerate([0,2]):
 for j,(xmin,xmax) in enumerate([(50,88),(15,51)]):
  ax=axes[li,j];ax.set_facecolor('#f5f5f5')
  tracks=[t for t in d['tracks'] if t['net'] not in {'/VM12','/S_EN_R_N','/PACK_PLUS','/L_A1','/L_A2','/L_B1','/L_B2','/R_A1','/R_A2','/R_B1','/R_B2'} and not(t['net']=='/GND' and min(t['start'][1],t['end'][1])>100)]+new
  for t in tracks:
   if not(t['via'] or t['layer']==layer):continue
   shape=Point(t['start']) if t['via'] else LineString([t['start'],t['end']])
   shape=shape.buffer(t['width']/2)
   ax.add_patch(Patch(list(shape.exterior.coords),fc=colors.get(t['net'],'#b0b4bc'),ec='none',alpha=.85))
  for p in d['pads']:
   for poly in p['polygons'].get(str(layer),[]):
    ax.add_patch(Patch(poly,fc='#336a3d' if p['net']=='/GND' else '#746c42',ec='none'))
   x,y=p['pos']
   if xmin<x<xmax and 98<y<117:
    ax.text(x,y,p['ref']+'.'+p['num']+'\n'+p['net'],fontsize=5,ha='center',va='center',color='black')
  ax.set(xlim=(xmin,xmax),ylim=(117.2,99),aspect='equal',title=str(layer));ax.grid(alpha=.2)
fig.tight_layout();fig.savefig(W/'debug.png',dpi=170)
