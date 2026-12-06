import sys
def net(vbat, iload, tload=40e-3, tstop=80e-3, rbat=0.05, step=2e-6, ten=1e-3, cgsx=0):
    return f"""* Coop carrier revD power path: battery -> F1 -> Q1 soft-start -> U3V70F12 (averaged) -> F2 -> VM12
.param VB={vbat} RBAT={rbat} ILOAD={iload} EFF=0.85
* --- battery + leads (internal R and lead L are ASSUMED) ---
Vb bat_i 0 {{VB}}
Rb bat_i bat_r {{RBAT}}
Lb bat_r pack 0.5u
* --- board copper (from layout geometry) + fuse cold R (ASSUMED) ---
Rpk pack f1a 2.0m
Rf1 f1a vbat 12m
Rvb vbat q1s 5.3m
* gate network
R1 q1s pg 100k
{('Cgsx q1s pg %g' % cgsx) if cgsx else ''}
R13 pg pgd 4.7k
C13 pg q1d 22n
Vsq q1d q1x 0
Rbi q1x bi 2.9m
* Q1 DMP2008USS - VDMOS approximation fit to datasheet (Vth -0.4..-1V, Rds 8.4m@-2.5V, Ciss 6.8n, Crss 0.59n@10V, Qgd 15.6n)
M1 q1d pg q1s q1s DMP2008 
.model DMP2008 VDMOS(pchan Vto=-0.7 Kp=66 lambda=0.01 Rg=2.9 Rd=1m Rs=1m Cgs=6.2n Cgdmax=3n Cgdmin=0.45n a=0.35 Cjo=1.2n Is=1e-11 N=1.1 Rb=3m)
* Q2 2N7002 generic
M2 pgd en_gpio 0 0 N7002
.model N7002 VDMOS(Vto=2.1 Kp=0.3 Rg=10 Cgs=40p Cgdmax=10p Cgdmin=3p Cjo=10p)
Vgpio gpio 0 PULSE(0 3.3 {ten} 20n 20n 1 2)
Rgp gpio en_gpio 100
R2 en_gpio 0 100k
* --- boost input caps: C3 100uF electrolytic (ESR ASSUMED 0.3) + module input ceramic (ASSUMED 10uF) ---
C3 bi c3e 100u
Rc3 c3e 0 0.3
Cmi bi 0 10u
* GND return copper (ASSUMED lumped into Rb/0 reference)
* --- U3V70F12 averaged model: UVLO 2.8 rising / 2.4 falling, 12V, input current limit 10A (Pololu product page) ---
Ven1 one 0 1
Suv one en bi 0 UVLO
Ren en 0 1k
.model UVLO SW(vt=2.6 vh=0.2 ron=1m roff=1e9)
Bout 0 vraw I = V(en)*max(0,min(20*(12-V(vraw)), 10*max(V(bi),0)*{{EFF}}/max(V(vraw),1)))
Bin bi 0 I = V(en)*max(0,min(20*(12-V(vraw)), 10*max(V(bi),0)*{{EFF}}/max(V(vraw),1)))*V(vraw)/(max(V(bi),0.5)*{{EFF}})
Cmo vraw 0 10u
Rraw vraw f2a 5.0m
Rf2 f2a vm12 40m
* VM12 bulk (ESR ASSUMED)
C4 vm12 c4e 470u
Rc4 c4e 0 0.05
C8 vm12 c8e 100u
Rc8 c8e 0 0.1
C9 vm12 c9e 100u
Rc9 c9e 0 0.1
C11 vm12 0 1u
* D1 P6KE18A: VBR min 17.1V
D1 0 vm12 TVS
.model TVS D(BV=17.1 IBV=1m Rs=0.05 Cjo=2n)
* trace to left driver A4 (longest path, from layout)
Rtl vm12 drvl 26.8m
* motor-driver supply load step (SCENARIO value, not a measured motor current)
Iload drvl 0 PWL(0 0 {tload} 0 {tload+1e-4} {{ILOAD}} {tstop} {{ILOAD}})
.tran {step} {tstop} 0 {step} uic
.control
run
let ibat = -i(Vb)
let iq1 = i(Vsq)
meas tran ibat_pk_on MAX ibat from=0.9m to={tload*0.95}
meas tran iq1_pk MAX iq1 from={ten-1e-4} to={tload*0.95}
meas tran hp_ibat MAX ibat from=0 to={ten-1e-5}
meas tran hp_vbi MAX v(bi) from=0 to={ten-1e-5}
meas tran hp_vm12 MAX v(vm12) from=0 to={ten-1e-5}
meas tran hp_en MAX v(en) from=0 to={ten-1e-5}
meas tran ibat_en MAX ibat from={ten} to={tload*0.95}
meas tran t_boost_on WHEN v(en)=0.5 RISE=1
meas tran ibat_pk_load MAX ibat from={tload} to={tstop}
meas tran vbi_min_load MIN v(bi) from={tload} to={tstop}
meas tran vbi_ss FIND v(bi) AT={tstop*0.99}
meas tran ibat_ss FIND ibat AT={tstop*0.99}
meas tran vdrv_ss FIND v(drvl) AT={tstop*0.99}
meas tran vdrv_min MIN v(drvl) from={tload} to={tstop}
meas tran vm12_pre FIND v(vm12) AT={tload*0.99}
meas tran vm12_max MAX v(vm12)
meas tran ien_min MIN v(en) from=5m to={tstop}
let pq1 = (v(q1s)-v(q1d))*iq1
meas tran pq1_pk MAX pq1 from={ten} to={ten+5e-3}
meas tran vq1_ss FIND v(q1s) AT={tstop*0.99}
let vdsq1 = v(q1s)-v(q1d)
meas tran vds_ss FIND vdsq1 AT={tstop*0.99}
meas tran ttwelve WHEN v(vm12)=11.5 RISE=1
wrdata out.csv v(bi) v(vm12) v(drvl) ibat iq1 v(pg) v(en)
quit
.endc
.end
"""
vb,il=float(sys.argv[1]),float(sys.argv[2]); ten=float(sys.argv[3]) if len(sys.argv)>3 else 1e-3; cg=float(sys.argv[4]) if len(sys.argv)>4 else 0
tl=ten+40e-3
open('run.cir','w').write(net(vb,il,tload=tl,tstop=tl+40e-3,ten=ten,cgsx=cg))
