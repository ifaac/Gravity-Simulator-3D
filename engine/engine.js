(function(){
var cv=document.getElementById("c"),ctx=cv.getContext("2d");
var $=function(i){return document.getElementById(i)};
var bodies=[],t=0,sel=null,running=true,accOK=false,uid=0,colorIndex=0,currentPreset=null;
var presets=window.GravitySimulatorPresets;
function activePresetDefinition(){return presets[currentPreset]||null}
function activePresetSettings(){var d=activePresetDefinition();return d?d.settings||{}:{}}
function activePhysicsSettings(){return activePresetSettings().physics||{}}
function activeIntegrationSettings(){return activePresetSettings().integration||{}}
var presetUIOwner=null,presetUIInstance=null;
function syncPresetUI(){
 var d=activePresetDefinition();
 if(presetUIOwner!==d){
  if(presetUIInstance&&typeof presetUIInstance.destroy==="function")presetUIInstance.destroy();
  presetUIInstance=null;presetUIOwner=d;
  var host=$("presetUiHost");if(host)host.innerHTML="";
  if(d&&typeof d.createUI==="function"&&host)presetUIInstance=d.createUI({container:host,reload:function(){load(currentPreset)}})||null;
 }
 if(presetUIInstance&&typeof presetUIInstance.update==="function")presetUIInstance.update({elapsedSimulationTime:t,selected:sel,bodies:bodies,view:view});
}
function isPresetPrimaryLabelBody(b){var d=activePresetDefinition();return !!(d&&typeof d.isPrimaryLabelBody==="function"&&d.isPrimaryLabelBody(b))}
function formatPresetSpeedLabel(b){var d=activePresetDefinition();return d&&typeof d.formatSpeedLabel==="function"?d.formatSpeedLabel(b):Math.hypot(b.vx,b.vy,b.vz).toPrecision(6)}
var view={cx:0,cy:0,cz:0,s:1},camera={yaw:-25,pitch:60,roll:0},followOffset={x:0,y:0,z:0},C={},drag=null,ptrs=new Map(),pinch=0,W=0,H=0,dpr=1,bodySizeScale=1,panReferenceScale=1;var spaceCanvas=document.createElement("canvas"),spaceCtx=spaceCanvas.getContext("2d");var backgroundStars=[],starTick=0,backgroundPanX=0,backgroundPanY=0;

/* ---------- preset loading ---------- */
function mk(n,m,x,y,vx,vy,h,z,vz,visualRadius){return{id:++uid,name:n,m:m,x:x,y:y,z:z==null?0:z,vx:vx,vy:vy,vz:vz==null?0:vz,visualRadius:visualRadius==null?null:visualRadius,ax:0,ay:0,az:0,hue:((colorIndex++)*137.50776405003785+42)%360,tr:[]}}
function drawnRadius(b){return b.visualRadius==null?1.8*Math.cbrt(b.m)*bodySizeScale:b.visualRadius*bodySizeScale}
function createPresetOrbit(center,name,mass,radius,angle,hue,gravity){
 var model=window.GravityPhysicsModels[gravity.model];
 if(!model||typeof model.createCircularOrbit!=="function")throw new Error("The active physics model does not provide circular-orbit initial conditions.");
 return model.createCircularOrbit({center:center,name:name,mass:mass,radius:radius,angle:angle,hue:hue,G:gravity.G,mk:mk});
}
var pre=$("preset");
Object.keys(presets).forEach(function(k){var d=presets[k];if(typeof d.isAvailable==="function"&&!d.isAvailable())return;var o=document.createElement("option");o.textContent="Preset: "+k;o.value=k;pre.appendChild(o)});
function load(k){
 var d=presets[k],settings=d&&d.settings||{},physics=settings.physics||{};
 if(!d)throw new Error("Unknown preset: "+k);
 if(!physics.model||!window.GravityPhysicsModels[physics.model])throw new Error("Unavailable physics model: "+physics.model);
 var integration=settings.integration||{};
 if(!integration.method||!window.GravityIntegrators[integration.method])throw new Error("Unavailable integrator: "+integration.method);
 currentPreset=k;colorIndex=0;comTrailBreaks=[];
 bodies=d.createBodies({mk:mk,G:physics.G,physics:physics,units:settings.units||{},orbit:function(c,n,m,r,a,h){return createPresetOrbit(c,n,m,r,a,h,physics)}});
 t=0;sel=null;followed=null;accOK=false;$("follow").value="none";
 followOffset={x:0,y:0,z:0};view.cx=0;view.cy=0;view.cz=0;backgroundPanX=0;backgroundPanY=0;
 camera.yaw=-25;camera.pitch=60;camera.roll=0;
 recordTrailSamples();syncCameraUI();fit();clearForm();info();
}
pre.onchange=function(){load(pre.value)};
/* ---------- physics / integrator / collision dispatch ---------- */
function accel(){
 var q=activePhysicsSettings(),model=window.GravityPhysicsModels[q.model];
 if(!model||typeof model.computeAccelerations!=="function")throw new Error("Invalid active physics model.");
 model.computeAccelerations({bodies:bodies,G:q.G,softening:q.softening,settings:q,units:activePresetSettings().units||{}});
 accOK=true;
}
function collide(){
 if(!$("merge").checked)return;
 var q=activePresetSettings().collision||{},model=window.GravityCollisionModels[q.model];
 if(!model||typeof model.resolve!=="function")return;
 var result=model.resolve({bodies:bodies,selected:sel,followed:followed,massRadiusScale:q.massRadiusScale});
 if(!result)return;bodies=result.bodies;sel=result.selected;followed=result.followed;if(result.changed)accOK=false;
}
function step(){
 var q=activeIntegrationSettings(),integrator=window.GravityIntegrators[q.method];
 if(!integrator||typeof integrator.advance!=="function")throw new Error("Invalid active integrator.");
 integrator.advance({bodies:bodies,timeStep:q.timeStep,substeps:q.substeps,computeAccelerations:accel,accelerationIsValid:function(){return accOK},collide:collide});
 t+=q.timeStep;recordTrailSamples();
}
function com(){
 var settings=activePhysicsSettings(),model=window.GravityPhysicsModels[settings.model];
 if(!model||typeof model.centerOfMass!=="function")throw new Error("The active physics model does not define its system centre.");
 return model.centerOfMass(bodies);
}

/* ---------- 3D camera and projection ---------- */
function clamp(x,a,b){return Math.max(a,Math.min(b,x))}
function basis(){
var y=camera.yaw*Math.PI/180,p=camera.pitch*Math.PI/180,r=camera.roll*Math.PI/180;
var cy=Math.cos(y),sy=Math.sin(y),cp=Math.cos(p),sp=Math.sin(p),cr=Math.cos(r),sr=Math.sin(r);
var r0=[cy,sy,0],u0=[-sp*sy,sp*cy,cp],n=[cp*sy,-cp*cy,sp];
return{right:[r0[0]*cr+u0[0]*sr,r0[1]*cr+u0[1]*sr,r0[2]*cr+u0[2]*sr],
up:[-r0[0]*sr+u0[0]*cr,-r0[1]*sr+u0[1]*cr,-r0[2]*sr+u0[2]*cr],n:n};
}
var camExtent=0;
function updateExtent(){camExtent=0;bodies.forEach(function(b){var d=Math.hypot(b.x-view.cx,b.y-view.cy,b.z-view.cz);if(d>camExtent)camExtent=d})}
function cameraDistance(){return Math.max(240,3*camExtent,2.4*Math.max(W,H)/Math.max(view.s,0.000001))}
function project3(x,y,z){
var b=basis(),dx=x-view.cx,dy=y-view.cy,dz=(z||0)-view.cz,D=cameraDistance();
var sx=dx*b.right[0]+dy*b.right[1]+dz*b.right[2];
var sy=dx*b.up[0]+dy*b.up[1]+dz*b.up[2];
var along=dx*b.n[0]+dy*b.n[1]+dz*b.n[2],depth=D-along;
if(depth<=D*0.015)return null;
var k=D/depth;
return{x:W/2+sx*view.s*k,y:H/2-sy*view.s*k,scale:view.s*k,depth:depth};
}
function w2s(x,y,z){var p=project3(x,y,z==null?0:z);return p?[p.x,p.y,p.scale,p.depth]:[NaN,NaN,0,-1]}
function s2w(px,py,planeZ){
var b=basis(),D=cameraDistance(),kx=(px-W/2)/(view.s*D),ky=(H/2-py)/(view.s*D);
var ox=view.cx+D*b.n[0],oy=view.cy+D*b.n[1],oz=view.cz+D*b.n[2];
var dx=-b.n[0]+kx*b.right[0]+ky*b.up[0],dy=-b.n[1]+kx*b.right[1]+ky*b.up[1],dz=-b.n[2]+kx*b.right[2]+ky*b.up[2];
if(Math.abs(dz)<1e-9)return[view.cx,view.cy];
var q=((planeZ==null?0:planeZ)-oz)/dz;if(q<0)return[view.cx,view.cy];return[ox+q*dx,oy+q*dy];
}
function fit(){if(!bodies.length||!W)return;var c=com(),d=bodies.map(function(b){return Math.hypot(b.x-c.x,b.y-c.y,b.z-c.z)}).sort(function(a,b){return a-b}),r=activePresetSettings().fitMode==="full-extent"?(d[d.length-1]||50):(d[Math.floor(d.length*0.92)]||d[d.length-1]||50);
r=Math.max(r*1.25,30);view.cx=c.x;view.cy=c.y;view.cz=c.z;view.s=Math.min(W,H)/2/r;panReferenceScale=view.s}
function panBy(dx,dy){var b=basis(),zoomRatio=view.s/Math.max(panReferenceScale,0.000001),factor=Math.min(16,Math.sqrt(Math.max(1,zoomRatio))),k=1/view.s;/* The camera moves 1:1 with the cursor; only the starfield is amplified at deep zoom. */backgroundPanX=(backgroundPanX+dx*factor*.12)%Math.max(W,1);backgroundPanY=(backgroundPanY+dy*factor*.12)%Math.max(H,1);/* Translate the camera target in full 3D. */var tx=(-dx*b.right[0]+dy*b.up[0])*k,ty=(-dx*b.right[1]+dy*b.up[1])*k,tz=(-dx*b.right[2]+dy*b.up[2])*k;view.cx+=tx;view.cy+=ty;view.cz+=tz;if($("follow").value!=="none"){followOffset.x+=tx;followOffset.y+=ty;followOffset.z+=tz}}
function onScreen(q){var p=project3(q.x,q.y,q.z);return p&&p.x>=0&&p.x<=W&&p.y>=0&&p.y<=H?p:null}
function bodyNear(px,py,maxD){var best=null,bd=1e12;bodies.forEach(function(q){var p=project3(q.x,q.y,q.z);if(!p||isHidden(q))return;var d=Math.hypot(p.x-px,p.y-py),on=p.x>=0&&p.x<=W&&p.y>=0&&p.y<=H,inside=d<=drawnRadius(q)*p.scale;if((inside||on&&d<=maxD)&&d<bd){bd=d;best=q}});return best}
/* How far a body's drawn disc is from a screen point (0 = the disc covers it). */
function discGap(q,px,py){var p=project3(q.x,q.y,q.z);if(!p)return null;var r=drawnRadius(q)*p.scale,d=Math.hypot(p.x-px,p.y-py);return{gap:Math.max(0,d-r),rel:d/Math.max(r,1),p:p,r:r}}
/* True if any part of the body is visible, even when its centre is off screen. */
function inView(q){var g=discGap(q,W/2,H/2);if(!g)return false;var p=g.p;return Math.hypot(p.x-clamp(p.x,0,W),p.y-clamp(p.y,0,H))<=g.r}
/* The body the camera is looking at: a large disc filling the view beats a small
   body that merely has its centre nearer to the middle of the screen. */
function bodyInView(){var best=null,bg=Infinity,br=Infinity;bodies.forEach(function(q){var g=discGap(q,W/2,H/2);if(g&&!isHidden(q)&&(g.gap<bg||g.gap===bg&&g.rel<br)){bg=g.gap;br=g.rel;best=q}});return best}
function screenRadius(b,scale){
  var r=drawnRadius(b)*scale;
  if(b.visualRadius==null)r=Math.max(r,1.8);
  var minScreenRadius=b.moon||b.planet||b.star?3:(b.presetAddedBody?activePresetSettings().addedBodyMinScreenRadius:0);
  return Number.isFinite(minScreenRadius)&&minScreenRadius>0?Math.max(r,minScreenRadius):r;
}
/* A body is hidden when a nearer disc covers its centre. */
function isHidden(q){var p=project3(q.x,q.y,q.z);if(!p)return true;return bodies.some(function(o){if(o===q)return false;var w=project3(o.x,o.y,o.z);return !!w&&w.depth<p.depth&&Math.hypot(w.x-p.x,w.y-p.y)<=screenRadius(o,w.scale)})}
/* Follow-selected mode keeps following the last selected body after you click away to deselect it. */
var followed=null;
function fsel(){if(sel){if(sel!==followed){/* a different body: centre on it, dropping the offset left over from the previous one */followOffset={x:0,y:0,z:0};followed=sel}return sel}return followed&&bodies.indexOf(followed)>=0?followed:null}
function focusOn(c){
var p=project3(c.x,c.y,c.z);if(!p)return;
var b=basis(),mx=(p.x-W/2)/view.s,my=(H/2-p.y)/view.s;
var v=[c.x-mx*b.right[0]-my*b.up[0],c.y-mx*b.right[1]-my*b.up[1],c.z-mx*b.right[2]-my*b.up[2]];
if($("follow").value!=="none"){followOffset.x+=v[0]-view.cx;followOffset.y+=v[1]-view.cy;followOffset.z+=v[2]-view.cz}
view.cx=v[0];view.cy=v[1];view.cz=v[2];
}
function zoomAt(px,py,f){
var mode=$("follow").value,hit=bodyNear(px,py,40),other=hit&&!(mode==="sel"&&hit===fsel());
if(hit&&other)focusOn(hit);
/* Barycentre mode zooms about the cursor, like free mode. */
if(mode==="com")other=true;
/* Never zoom around a followed target that is off screen: use the cursor instead. */
else if(mode!=="none"){var target=fsel();if(target&&!onScreen(target))other=true}
var old=view.s;view.s=clamp(view.s*f,0.0005,500);
if(mode!=="none"&&!other){/* the followed target keeps its place on screen */
var g=old/view.s;followOffset.x*=g;followOffset.y*=g;followOffset.z*=g;return}
/* Keep the point under the cursor fixed, at the depth of the view target. */
var b=basis(),k=1/old-1/view.s,mx=(px-W/2)*k,my=(H/2-py)*k;
var sx=mx*b.right[0]+my*b.up[0],sy=mx*b.right[1]+my*b.up[1],sz=mx*b.right[2]+my*b.up[2];
view.cx+=sx;view.cy+=sy;view.cz+=sz;
if(mode!=="none"){followOffset.x+=sx;followOffset.y+=sy;followOffset.z+=sz}
}
/* Turn the camera around the first of these that applies:
   1. the pivot already chosen for this drag;
   2. COM mode near the Fit All zoom: the barycentre;
   3. a selected body in view, or in follow mode the followed body in view;
   4. the barycentre, if on screen (any zoom in COM mode; near Fit All zoom in free mode);
   5. otherwise the body in view, so deep zoom does not swing it away. */
function setCamera(yaw,pitch,roll){
var f=$("follow").value,m=com(),c=null;
/* Keep one pivot for a whole drag, so another body cannot take over half way. */
var kept=drag&&drag.pivot;
if(kept==="com")c=m;
else if(kept&&bodies.indexOf(kept)>=0)c=kept;
else if(f==="com"&&onScreen(m)&&view.s<=panReferenceScale*2)c=m;
else if(sel&&inView(sel))c=sel;
else if(f==="sel"&&fsel()&&inView(fsel()))c=fsel();
else if(f!=="sel"&&onScreen(m)&&(f==="com"||bodies.length>1&&view.s<=panReferenceScale*2))c=m;
else c=bodyInView();
if(drag&&c)drag.pivot=c===m?"com":c;
if(c)focusOn(c);else c={x:view.cx,y:view.cy,z:view.cz};
var o=basis(),d=[view.cx-c.x,view.cy-c.y,view.cz-c.z];
var u=[o.right,o.up,o.n].map(function(a){return d[0]*a[0]+d[1]*a[1]+d[2]*a[2]});
camera.yaw=yaw;camera.pitch=pitch;camera.roll=roll;
var b=basis(),v=[0,1,2].map(function(i){return u[0]*b.right[i]+u[1]*b.up[i]+u[2]*b.n[i]});
if(f!=="none"){followOffset.x+=c.x+v[0]-view.cx;followOffset.y+=c.y+v[1]-view.cy;followOffset.z+=c.z+v[2]-view.cz}
view.cx=c.x+v[0];view.cy=c.y+v[1];view.cz=c.z+v[2];
syncCameraUI();
}
function syncCameraUI(){
$("camYaw").value=Math.round(camera.yaw);$("camPitch").value=Math.round(camera.pitch);$("camRoll").value=Math.round(camera.roll);
$("yawVal").textContent=Math.round(camera.yaw)+"°";$("pitchVal").textContent=Math.round(camera.pitch)+"°";$("rollVal").textContent=Math.round(camera.roll)+"°";
}
function resetCamera(top){if(top)setCamera(0,90,0);else setCamera(-25,60,0);
var f=$("follow").value,c=(f==="sel"&&fsel())?fsel():com();view.cx=c.x;view.cy=c.y;view.cz=c.z;followOffset={x:0,y:0,z:0}}
function recordTrailSamples(){var c=com();bodies.forEach(function(b){if(!b.tr)b.tr=[];b.tr.push([b.x,b.y,b.z,c.x,c.y,c.z])})}
function clearTrailHistory(){var c=com();bodies.forEach(function(b){b.tr=[[b.x,b.y,b.z,c.x,c.y,c.z]];b.trailBreaks=null});comTrailBreaks=[]}
/* Express every historical path in the current camera reference frame.
   In selected-follow mode, reframe each sample relative to the followed body's
   corresponding historical position, then place that frame at the body's current position. */
function trailPoint(b,i){
var p=b.tr[i],f=$("follow").value;
if(f==="com"){var c=com0;return[p[0]-p[3]+c.x,p[1]-p[4]+c.y,p[2]-p[5]+c.z]}
var fb=f==="sel"?fsel():null;
if(fb){
 var ri=fb.tr.length-b.tr.length+i,r=fb.tr[ri];
 if(!r)return null;
 return[p[0]-r[0]+fb.x,p[1]-r[1]+fb.y,p[2]-r[2]+fb.z];
}
return p;
}
var com0={x:0,y:0,z:0},comTrailBreaks=[];
function hasTrailBreak(b,a,i){return!!(b&&b.trailBreaks&&b.trailBreaks.some(function(k){return k>a&&k<=i}))}
/* A break belongs to the body's own path or to the current camera reference frame. */
function trailSegmentBroken(b,a,i){
 if(hasTrailBreak(b,a,i))return true;
 var f=$("follow").value;
 if(f==="com")return comTrailBreaks.some(function(k){return k>a&&k<=i});
 if(f==="sel"){
  var fb=fsel();
  if(fb&&fb!==b){
   var offset=fb.tr.length-b.tr.length;
   return hasTrailBreak(fb,offset+a,offset+i);
  }
 }
 return false;
}

/* ---------- drawing ---------- */
function colors(){var s=getComputedStyle(document.documentElement);C={sky:s.getPropertyValue("--sky").trim(),ink:s.getPropertyValue("--ink").trim(),mute:s.getPropertyValue("--mute").trim(),acc:s.getPropertyValue("--accent").trim(),star:s.getPropertyValue("--star").trim(),lit:s.getPropertyValue("--lit").trim(),bodyHueShift:parseFloat(s.getPropertyValue("--body-hue-shift"))||0,bodySaturation:s.getPropertyValue("--body-saturation").trim()||"90%",bodyLightness:s.getPropertyValue("--body-lightness").trim()||"66%",line:s.getPropertyValue("--line").trim()}}
function col(b,a){var hue=b.hue+(b.fixedHue?0:C.bodyHueShift);return "hsla("+((hue%360+360)%360)+","+(b.colorSaturation||C.bodySaturation)+","+(b.colorLightness||C.bodyLightness)+","+(a==null?1:a)+")"}
function paintSpaceBackground(){
if(!W||!H)return;
backgroundStars=[];
spaceCanvas.width=Math.max(1,Math.round(W*dpr));
spaceCanvas.height=Math.max(1,Math.round(H*dpr));
spaceCtx.setTransform(dpr,0,0,dpr,0,0);

/* Clean deep-space gradient: no galaxies, nebula blobs, or glow clouds. */
var bg=spaceCtx.createLinearGradient(0,0,W,H);
bg.addColorStop(0,"#03030d");
bg.addColorStop(.38,"#050817");
bg.addColorStop(.72,"#030a12");
bg.addColorStop(1,"#02050b");
spaceCtx.fillStyle=bg;
spaceCtx.fillRect(0,0,W,H);

/* Dense, independent flickering stars; each is rendered as a small point. */
var rnd=seededRandom(20261221);
/* Store stars as fixed directions on a celestial sphere, not fixed screen pixels. */
var count=Math.min(30000,Math.max(12000,Math.round(W*H/55)));
var colors=["#ffffff","#d9e8ff","#b8dfff","#c9baff","#b9ecdf"];
for(var i=0;i<count;i++){
  var bright=rnd();
  var radius=bright>.975?.95+rnd()*.85:.30+rnd()*.72;
  var tint=Math.floor(rnd()*colors.length);
  var vertical=1-2*rnd(),azimuth=rnd()*Math.PI*2,ring=Math.sqrt(Math.max(0,1-vertical*vertical));
  backgroundStars.push({
    dx:ring*Math.cos(azimuth),
    dy:ring*Math.sin(azimuth),
    dz:vertical,
    r:radius,
    alpha:.30+rnd()*.68,
    color:colors[tint],
    phase:rnd()*Math.PI*2,
    twinkle:.018+rnd()*.075
  });
}

/* A restrained edge vignette; no bright or blurred structures. */
var m=Math.max(W,H);
var vignette=spaceCtx.createRadialGradient(W*.5,H*.48,Math.min(W,H)*.24,W*.5,H*.48,m*.78);
vignette.addColorStop(0,"rgba(0,0,0,0)");
vignette.addColorStop(1,"rgba(0,0,5,.36)");
spaceCtx.fillStyle=vignette;
spaceCtx.fillRect(0,0,W,H);
}
function seededRandom(seed){return function(){seed=(seed*1664525+1013904223)>>>0;return seed/4294967296}}

/* ---------- nebulae v2: smooth flowing clouds, fixed to the sky, colours drift and pulse (Theme button toggles) ---------- */
var nebulaOn=true,nebCanvas=document.createElement("canvas"),nebCtx=nebCanvas.getContext("2d"),nebImg=null,nebDither=null,nebGrain=null,nebRGB=[0,0,0],nebReduce=matchMedia("(prefers-reduced-motion: reduce)").matches;
var nebTable=(function(){var r=seededRandom(77031977),t=new Float32Array(1024);for(var i=0;i<1024;i++)t[i]=r();return t})();
function nebVal(ix,iy,iz){return nebTable[((ix*73856093)^(iy*19349663)^(iz*83492791))&1023]}
function nebNoise(x,y,z){
  var ix=Math.floor(x),iy=Math.floor(y),iz=Math.floor(z),fx=x-ix,fy=y-iy,fz=z-iz;
  fx=fx*fx*(3-2*fx);fy=fy*fy*(3-2*fy);fz=fz*fz*(3-2*fz);
  var a=nebVal(ix,iy,iz),b=nebVal(ix+1,iy,iz),c=nebVal(ix,iy+1,iz),d=nebVal(ix+1,iy+1,iz),
      e=nebVal(ix,iy,iz+1),f=nebVal(ix+1,iy,iz+1),g=nebVal(ix,iy+1,iz+1),h=nebVal(ix+1,iy+1,iz+1);
  var x1=a+(b-a)*fx,x2=c+(d-c)*fx,x3=e+(f-e)*fx,x4=g+(h-g)*fx,y1=x1+(x2-x1)*fy,y2=x3+(x4-x3)*fy;
  return y1+(y2-y1)*fz;
}
/* Each octave is rotated and scaled, so the noise lattice never lines up into a grid. */
function nebFbm(x,y,z){
  var s=0,a=.55,i,nx,ny,nz;
  for(i=0;i<3;i++){
    s+=a*nebNoise(x,y,z);a*=.5;
    nx=2.03*(.36*x+.48*y-.8*z);ny=2.03*(-.8*x+.6*y);nz=2.03*(.48*x+.64*y+.6*z);x=nx;y=ny;z=nz;
  }
  return s;
}
function nebHue(h,out){
  var c=.95*(1-Math.abs(2*.58-1)),hp=h/60,x=c*(1-Math.abs(hp%2-1)),m=.58-c/2,r=0,g=0,bb=0;
  if(hp<1){r=c;g=x}else if(hp<2){r=x;g=c}else if(hp<3){g=c;bb=x}else if(hp<4){g=x;bb=c}else if(hp<5){r=x;bb=c}else{r=c;bb=x}
  out[0]=(r+m)*255;out[1]=(g+m)*255;out[2]=(bb+m)*255;
}
function nebRender(data,nw,nh,W,H,focal,b,panX,panY,time,dither){
  var i=0,j,k,pxW=W/nw,pxH=H/nh,rgb=nebRGB;
  for(j=0;j<nh;j++){
    var v=(H/2+panY-(j+.5)*pxH)/focal;
    for(k=0;k<nw;k++,i+=4){
      var u=((k+.5)*pxW-panX-W/2)/focal;
      var dx=u*b.right[0]+v*b.up[0]-b.n[0],dy=u*b.right[1]+v*b.up[1]-b.n[1],dz=u*b.right[2]+v*b.up[2]-b.n[2],il=1/Math.sqrt(dx*dx+dy*dy+dz*dz);
      var px=dx*il*1.5+time*.011,py=dy*il*1.5+time*.007,pz=dz*il*1.5;
      var F=nebFbm(px,py,pz),m=(F-.38)/.34;
      if(m<=0){data[i+3]=0;continue}
      if(m>1)m=1;m=m*m*(3-2*m);
      var ridge=1-Math.abs(2*nebNoise(px*3.1+9.2,py*3.1,pz*3.1+4.7)-1);
      var hf=nebNoise(px*.45+17.3,py*.45,pz*.45);
      var inten=m*(.45+.55*ridge*ridge);
      var pulse=.82+.18*Math.sin(time*.8+hf*12.6);
      nebHue((hf*480+time*14+F*60)%360,rgb);
      data[i]=rgb[0];data[i+1]=rgb[1];data[i+2]=rgb[2];
      data[i+3]=inten*.68*pulse*255+dither[(j*nw+k)];
    }
  }
}
function drawNebulae(){
  if(!nebulaOn||!W||!H)return;
  var nw=Math.max(8,Math.round(W/12)),nh=Math.max(8,Math.round(H/12));
  if(nebCanvas.width!==nw||nebCanvas.height!==nh){
    nebCanvas.width=nw;nebCanvas.height=nh;nebImg=nebCtx.createImageData(nw,nh);
    nebDither=new Float32Array(nw*nh);for(var q=0;q<nebDither.length;q++)nebDither[q]=Math.random()-.5;
  }
  var b=basis(),focal=Math.max(80,Math.min(W,H)*.58),time=nebReduce?0:performance.now()/1000;
  nebRender(nebImg.data,nw,nh,W,H,focal,b,backgroundPanX,backgroundPanY,time,nebDither);
  nebCtx.putImageData(nebImg,0,0);
  ctx.save();ctx.imageSmoothingEnabled=true;ctx.imageSmoothingQuality="high";ctx.drawImage(nebCanvas,0,0,W,H);
  if(!nebGrain){var gc=document.createElement("canvas");gc.width=gc.height=128;var gx=gc.getContext("2d"),gi=gx.createImageData(128,128);
    for(var m=0;m<gi.data.length;m+=4){var gv=Math.floor(Math.random()*3);gi.data[m]=gi.data[m+1]=gi.data[m+2]=gv;gi.data[m+3]=255}
    gx.putImageData(gi,0,0);nebGrain=ctx.createPattern(gc,"repeat")}
  ctx.globalCompositeOperation="lighter";ctx.fillStyle=nebGrain;ctx.fillRect(0,0,W,H);ctx.restore();
}

function drawStarfield(){
  starTick++;
  var b=basis(),focal=Math.max(80,Math.min(W,H)*.58);
  for(var i=0;i<backgroundStars.length;i++){
    var star=backgroundStars[i];
    /* Project each fixed sky direction through the current yaw, pitch and roll. */
    var forward=-(star.dx*b.n[0]+star.dy*b.n[1]+star.dz*b.n[2]);
    if(forward<=.04)continue;
    var horizontal=star.dx*b.right[0]+star.dy*b.right[1]+star.dz*b.right[2];
    var vertical=star.dx*b.up[0]+star.dy*b.up[1]+star.dz*b.up[2];
    var sx=W/2+horizontal*focal/forward+backgroundPanX;
    var sy=H/2-vertical*focal/forward+backgroundPanY;
    if(sx< -3||sy< -3||sx>W+3||sy>H+3)continue;
    var pulse=.18+.82*(.5+.5*Math.sin(starTick*star.twinkle+star.phase));
    ctx.globalAlpha=star.alpha*pulse;
    ctx.fillStyle=star.color;
    ctx.beginPath();
    ctx.arc(sx,sy,star.r,0,Math.PI*2);
    ctx.fill();
  }
  ctx.globalAlpha=1;
}

/* front=false draws the whole ring, behind the planet; front=true repaints the near half where it crosses the disc. */
function drawRing(b,front,disc){
  var ring={inner:b.ring.inner*bodySizeScale,outer:b.ring.outer*bodySizeScale,color:b.ring.color},n=b.ring.normal,ref=Math.abs(n[2])<0.9?[0,0,1]:[1,0,0];
  var u=[n[1]*ref[2]-n[2]*ref[1],n[2]*ref[0]-n[0]*ref[2],n[0]*ref[1]-n[1]*ref[0]],ul=Math.hypot(u[0],u[1],u[2]);
  if(!(ul>0))return;u=u.map(function(v){return v/ul});
  var v=[n[1]*u[2]-n[2]*u[1],n[2]*u[0]-n[0]*u[2],n[0]*u[1]-n[1]*u[0]],count=128,centre=w2s(b.x,b.y,b.z)[3];
  function at(r,i){var a=i*Math.PI*2/count,c=Math.cos(a),q=Math.sin(a);return w2s(b.x+r*(u[0]*c+v[0]*q),b.y+r*(u[1]*c+v[1]*q),b.z+r*(u[2]*c+v[2]*q))}
  var area=new Path2D(),edges=new Path2D();
  for(var i=0;i<count;i++){
    if(front&&!(at((ring.inner+ring.outer)/2,i+.5)[3]<centre))continue;
    var o0=at(ring.outer,i),o1=at(ring.outer,i+1),i1=at(ring.inner,i+1),i0=at(ring.inner,i);
    if(!(o0[3]>0&&o1[3]>0&&i0[3]>0&&i1[3]>0))continue;
    area.moveTo(o0[0],o0[1]);area.lineTo(o1[0],o1[1]);area.lineTo(i1[0],i1[1]);area.lineTo(i0[0],i0[1]);area.closePath();
    edges.moveTo(o0[0],o0[1]);edges.lineTo(o1[0],o1[1]);edges.moveTo(i0[0],i0[1]);edges.lineTo(i1[0],i1[1]);
  }
  ctx.save();if(front){ctx.beginPath();ctx.arc(disc[0],disc[1],disc[2],0,6.2832);ctx.clip()}ctx.fillStyle=ring.color;ctx.fill(area);ctx.strokeStyle=ring.color;ctx.lineWidth=1.1;ctx.stroke(edges);ctx.restore();
}

/* ---------- Mobile only: tidy, non-overlapping canvas labels. Desktop drawing is untouched. ---------- */
var mobileMQ=matchMedia("(max-width:760px), (max-height:520px) and (pointer:coarse)");
function drawMobileLabels(list,discs){
  if(!list.length)return;
  var pad=3,hh=14,gap=6,blocked=[],cr=cv.getBoundingClientRect();
  ctx.save();ctx.font="10px system-ui,sans-serif";ctx.textAlign="left";ctx.textBaseline="middle";
  /* keep clear of the HUD and the clock, which sit on top of the canvas */
  ["hud"].forEach(function(id){var e=$(id);if(e&&e.offsetWidth){var r=e.getBoundingClientRect();blocked.push([r.left-cr.left-3,r.top-cr.top-3,r.right-cr.left+3,r.bottom-cr.top+3])}});document.querySelectorAll(".preset-ui-avoid-labels").forEach(function(e){if(e.offsetWidth){var r=e.getBoundingClientRect();blocked.push([r.left-cr.left-3,r.top-cr.top-3,r.right-cr.left+3,r.bottom-cr.top+3])}});
  function hits(x0,y0,x1,y1,own){
    if(x0<3||y0<3||x1>W-3||y1>H-3)return true;
    var a;for(a=0;a<blocked.length;a++){var q=blocked[a];if(x0<q[2]&&x1>q[0]&&y0<q[3]&&y1>q[1])return true}
    for(a=0;a<discs.length;a++){var d=discs[a];if(d.b===own)continue;if(x0<d.x+d.r&&x1>d.x-d.r&&y0<d.y+d.r&&y1>d.y-d.r)return true}
    return false;
  }
  /* The selected body's name goes first, then its speed, then heavier bodies; any label that cannot fit without overlapping is hidden. */
  list.sort(function(a,b){return(b.name?1:0)-(a.name?1:0)||(b.b===sel?1:0)-(a.b===sel?1:0)||b.b.m-a.b.m});
  list.slice(0,70).forEach(function(l){
    var w=ctx.measureText(l.text).width+2*pad,tip=l.tx!=null,ax=tip?l.tx:l.px,ay=tip?l.ty:l.py,g=tip?gap:l.r+gap,
    c=[[g,-hh/2],[-g-w,-hh/2],[-w/2,-g-hh],[-w/2,g],[g*.8,-g*.8-hh],[g*.8,g*.8],[-g*.8-w,-g*.8-hh],[-g*.8-w,g*.8]],
    key=l.name?"_mobN":"_mobS",start=l.b[key]|0,at=null,slot=start%8,t,s;
    for(t=0;t<8&&!at;t++){s=(start+t)%8;var x=ax+c[s][0],y=ay+c[s][1];if(!hits(x,y,x+w,y+hh,l.b)){at=[x,y];slot=s}}
    if(!at){if(!l.name)return;at=[clamp(ax+c[slot][0],3,W-w-3),clamp(ay+c[slot][1],3,H-hh-3)]}
    l.b[key]=slot;blocked.push([at[0],at[1],at[0]+w,at[1]+hh]);
    ctx.fillStyle="rgba(3,7,18,.82)";ctx.fillRect(at[0],at[1],w,hh);
    if(l.name){ctx.strokeStyle=C.acc;ctx.lineWidth=1;ctx.strokeRect(at[0]+.5,at[1]+.5,w-1,hh-1)}
    ctx.fillStyle="#ffffff";ctx.fillText(l.text,at[0]+pad,at[1]+hh/2+.5);
  });
  ctx.restore();
}

function draw(){
updateExtent();
ctx.setTransform(dpr,0,0,dpr,0,0);ctx.drawImage(spaceCanvas,0,0,W,H);drawNebulae();drawStarfield();
if($("trails").checked){
com0=com();
ctx.lineWidth=1.35;ctx.lineJoin="round";
bodies.forEach(function(b){var n=b.tr.length;if(n<2)return;ctx.strokeStyle=col(b,.58);ctx.beginPath();
/* Keep the complete history in memory, but sample long paths for responsive rendering. */
var stride=Math.pow(2,Math.max(0,Math.ceil(Math.log2((n-1)/3500)))),started=false,last=-1;
for(var i=0;i<n;i+=stride){var w=trailPoint(b,i),p=w&&project3(w[0],w[1],w[2]);if(!p){started=false;continue}if(trailSegmentBroken(b,last,i))started=false;if(!started){ctx.moveTo(p.x,p.y);started=true}else ctx.lineTo(p.x,p.y);last=i}
if(last!==n-1){var e=trailPoint(b,n-1),q=e&&project3(e[0],e[1],e[2]);if(q){if(!started||trailSegmentBroken(b,last,n-1))ctx.moveTo(q.x,q.y);else ctx.lineTo(q.x,q.y)}}ctx.stroke();
});
}
/* Painter's order: draw farther visible body centres first, nearer ones last.
   Sort a separate render list so the simulation's body order is never changed. */
var drawOrder=bodies.map(function(b){return{body:b,projection:w2s(b.x,b.y,b.z)}})
  .sort(function(a,b){return b.projection[3]-a.projection[3]});
var mobLayout=mobileMQ.matches,mobLabels=[],mobDiscs=[],presetPrimaryNameLabels=[];
drawOrder.forEach(function(item){var b=item.body,p=item.projection;if(p[3]<=0||!Number.isFinite(p[0])||p[0]<-70||p[1]<-70||p[0]>W+70||p[1]>H+70)return;var r=screenRadius(b,p[2]);if(!(r>0))return;if(mobLayout)mobDiscs.push({x:p[0],y:p[1],r:r,b:b});
if(isPresetPrimaryLabelBody(b)){if(mobLayout){mobLabels.push({b:b,text:b.name||"Body",px:p[0],py:p[1],r:Math.max(drawnRadius(b)*p[2],1.8),name:true})}else{presetPrimaryNameLabels.push({b:b,p:p,r:r})}}
if(b.ring)drawRing(b,false);
ctx.fillStyle=col(b);ctx.beginPath();ctx.arc(p[0],p[1],r,0,6.2832);ctx.fill();
if(b.planet||b.star){ctx.strokeStyle="#fff";ctx.lineWidth=1;ctx.stroke()}
if(b.ring)drawRing(b,true,[p[0],p[1],r+1]);
if(b===sel){ctx.strokeStyle=C.acc;ctx.lineWidth=2;ctx.beginPath();ctx.arc(p[0],p[1],r+5,0,6.2832);ctx.stroke()}
if($("vecs").checked){var k=12,q=w2s(b.x+b.vx*k,b.y+b.vy*k,b.z+b.vz*k);if(q[3]>0&&Number.isFinite(q[0])&&Number.isFinite(q[1])){
/* Draw a directional arrow; its length remains proportional to velocity. */
var dx=q[0]-p[0],dy=q[1]-p[1],ang=Math.atan2(dy,dx),alen=Math.hypot(dx,dy);
ctx.strokeStyle=C.acc;ctx.fillStyle=C.acc;ctx.lineWidth=1.6;ctx.beginPath();ctx.moveTo(p[0],p[1]);ctx.lineTo(q[0],q[1]);ctx.stroke();
if(alen>5){ctx.beginPath();ctx.moveTo(q[0],q[1]);ctx.lineTo(q[0]-6*Math.cos(ang-.48),q[1]-6*Math.sin(ang-.48));ctx.lineTo(q[0]-6*Math.cos(ang+.48),q[1]-6*Math.sin(ang+.48));ctx.closePath();ctx.fill()}
/* Speed is the magnitude of the physical velocity, not the projected arrow length. */
var label=formatPresetSpeedLabel(b),lx=q[0]+7,ly=q[1]-7;if(mobLayout){mobLabels.push({b:b,text:label,tx:q[0],ty:q[1],px:p[0],py:p[1],r:r})}else{ctx.font="11px system-ui,sans-serif";ctx.textAlign="left";ctx.textBaseline="middle";var tw=ctx.measureText(label).width;ctx.fillStyle="rgba(3,7,18,.82)";ctx.fillRect(lx-3,ly-8,tw+6,16);ctx.fillStyle="#ffffff";ctx.fillText(label,lx,ly);ctx.textBaseline="alphabetic"}}}
});
presetPrimaryNameLabels.forEach(function(l){ctx.fillStyle=C.ink;ctx.font="12px system-ui,sans-serif";ctx.fillText(l.b.name||"Body",l.p[0]+Math.max(drawnRadius(l.b)*l.p[2],1.8)+9,l.p[1]-8)});
if(sel&&!isPresetPrimaryLabelBody(sel)){var p=w2s(sel.x,sel.y,sel.z);if(p[3]>0){if(mobLayout){mobLabels.push({b:sel,text:sel.name||"Body",px:p[0],py:p[1],r:Math.max(drawnRadius(sel)*p[2],1.8),name:true})}else{ctx.fillStyle=C.ink;ctx.font="12px system-ui,sans-serif";ctx.fillText(sel.name||"Body",p[0]+Math.max(drawnRadius(sel)*p[2],1.8)+9,p[1]-8)}}}
if(mobLayout)drawMobileLabels(mobLabels,mobDiscs);
if(drag&&drag.mode==="place"){var q=drag.cur;ctx.strokeStyle=C.acc;ctx.lineWidth=2;ctx.setLineDash([6,5]);ctx.beginPath();ctx.moveTo(drag.sx,drag.sy);ctx.lineTo(q[0],q[1]);ctx.stroke();ctx.setLineDash([]);ctx.fillStyle=C.acc;ctx.beginPath();ctx.arc(drag.sx,drag.sy,4,0,6.2832);ctx.fill()}
}

function escapeHtml(v){return String(v).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")}
function info(){
 var d=activePresetDefinition(),time=d&&typeof d.formatTimeLabel==="function"?d.formatTimeLabel(t):"t = <b>"+t.toPrecision(7)+"</b>";
 var h=time+" · <b>"+bodies.length+"</b> bodies · zoom <b>"+view.s.toPrecision(3)+"</b>× · camera <b>"+Math.round(camera.yaw)+"° / "+Math.round(camera.pitch)+"° / "+Math.round(camera.roll)+"°</b>";
 if($("follow").value==="sel"&&fsel())h+=" · holding <b>"+escapeHtml(String(fsel().name||"Body"))+"</b>";
 var c={selected:sel,bodies:bodies,t:t,view:view,camera:camera,physics:activePhysicsSettings(),units:activePresetSettings().units||{}};
 if(sel){if(d&&typeof d.formatSelectedHud==="function")h+=d.formatSelectedHud(c)||"";else h+="<br><b>"+escapeHtml(String(sel.name||"Body").toUpperCase())+"</b>: m <b>"+sel.m.toPrecision(7)+"</b> · speed <b>"+Math.hypot(sel.vx,sel.vy,sel.vz).toPrecision(7)+"</b>"}
 var label=sel?"Selected: "+(sel.name||"Body")+" (editing)":"No body selected";
 if(sel&&d&&typeof d.formatSelectionStatus==="function")label+=d.formatSelectionStatus(sel,c)||"";
 $("hud").innerHTML=h;$("sel").textContent=label;syncPresetUI();
}
var filled={};
function fillForm(){if(!sel)return;$("m").value=String(sel.m);$("name").value=sel.name;$("x").value=String(sel.x);$("y").value=String(sel.y);$("z").value=String(sel.z);$("vx").value=String(sel.vx);$("vy").value=String(sel.vy);$("vz").value=String(sel.vz);["m","name","x","y","z","vx","vy","vz"].forEach(function(k){filled[k]=$(k).value})}
function clearForm(){$("m").value="1";$("name").value="";$("x").value="0";$("y").value="0";$("z").value="0";$("vx").value="0";$("vy").value="0";$("vz").value="0"}
function syncSpeedUI(){$("speedVal").textContent=(+$("speed").value).toFixed(1)+"×"}

/* ---------- loop ---------- */
var frame=0;
function loop(){if(running){var n=+$("speed").value;/* Check collisions after every fixed integration step. */for(var i=0;i<n;i++){step();collide()}frame++}
var f=$("follow").value;if(f==="com"){var c=com();view.cx=c.x+followOffset.x;view.cy=c.y+followOffset.y;view.cz=c.z+followOffset.z}else if(f==="sel"&&fsel()){var fb=fsel();view.cx=fb.x+followOffset.x;view.cy=fb.y+followOffset.y;view.cz=fb.z+followOffset.z}
draw();if(frame%3===0||!running)info();requestAnimationFrame(loop)}

/* ---------- interaction ---------- */
function resize(){var r=cv.getBoundingClientRect();dpr=window.devicePixelRatio||1;W=r.width;H=r.height;cv.width=Math.round(W*dpr);cv.height=Math.round(H*dpr);paintSpaceBackground()}
function pos(e){var r=cv.getBoundingClientRect();return[e.clientX-r.left,e.clientY-r.top]}
var handTimer=null,pinchMid=null;
function hideHand(){if(handTimer){clearTimeout(handTimer);handTimer=null}handEl.classList.remove("visible","closed")}
var handEl=$("handCursor");
function showHand(p,closed,fadeAfter){if(!handEl)return;if(handTimer){clearTimeout(handTimer);handTimer=null}handEl.style.left=(p[0]-5)+"px";handEl.style.top=(p[1]-2)+"px";handEl.classList.toggle("closed",!!closed);handEl.classList.add("visible");if(fadeAfter>0)handTimer=setTimeout(hideHand,fadeAfter)}
function pick(px,py){var best=null,bd=1e9;bodies.forEach(function(b){var p=w2s(b.x,b.y,b.z);if(p[3]<=0||isHidden(b))return;var d=Math.hypot(p[0]-px,p[1]-py);if(d<bd&&d<Math.max(16,drawnRadius(b)*p[2]+6)){bd=d;best=b}});return best}
cv.addEventListener("contextmenu",function(e){e.preventDefault()});
cv.addEventListener("pointerdown",function(e){cv.setPointerCapture(e.pointerId);var p=pos(e);showHand(p,true,0);ptrs.set(e.pointerId,p);
if(ptrs.size===2){drag=null;var a=Array.from(ptrs.values());pinch=Math.hypot(a[0][0]-a[1][0],a[0][1]-a[1][1]);pinchMid=[(a[0][0]+a[1][0])/2,(a[0][1]+a[1][1])/2];return}
if(e.button===2){drag={mode:"pan",last:p,moved:0,selectOnClick:false}}
else if($("place").checked){drag={mode:"place",sx:p[0],sy:p[1],cur:p}}
/* touch: one finger falls through to the orbit branch below; two fingers are handled above (pan + pinch zoom) */
else{drag={mode:"rotate",last:p,moved:0,roll:e.ctrlKey}};
if(drag&&drag.mode!=="place")cv.classList.add("grabbing");
});
cv.addEventListener("pointermove",function(e){var p=pos(e),held=!!(e.buttons||drag||ptrs.size);showHand(p,held,held?0:900);if(!ptrs.has(e.pointerId))return;ptrs.set(e.pointerId,p);
if(ptrs.size===2){var a=Array.from(ptrs.values()),d=Math.hypot(a[0][0]-a[1][0],a[0][1]-a[1][1]),mid=[(a[0][0]+a[1][0])/2,(a[0][1]+a[1][1])/2];if(pinchMid)panBy(mid[0]-pinchMid[0],mid[1]-pinchMid[1]);if(pinch>0)zoomAt(mid[0],mid[1],d/pinch);pinch=d;pinchMid=mid;return}
if(!drag)return;if(drag.mode==="place"){drag.cur=p}
else{var dx=p[0]-drag.last[0],dy=p[1]-drag.last[1];drag.moved+=Math.abs(dx)+Math.abs(dy);
if(drag.mode==="rotate"){
if(e.ctrlKey||drag.roll)setCamera(camera.yaw,camera.pitch,clamp(camera.roll+dx*.45,-180,180));
else setCamera(clamp(camera.yaw+dx*.45,-180,180),clamp(camera.pitch-dy*.45,-90,90),camera.roll);
}else if(drag.moved>4){panBy(dx,dy)}drag.last=p}
});
function up(e){var p=pos(e);ptrs.delete(e.pointerId);showHand(p,false,750);if(ptrs.size<2)pinch=0;if(!drag)return;
if(drag.mode==="place"){var planeZ=+$("z").value||0,w=s2w(drag.sx,drag.sy,planeZ),v=s2w(p[0],p[1],planeZ);addBody(w[0],w[1],planeZ,(v[0]-w[0])*0.1,(v[1]-w[1])*0.1,+$("vz").value||0)}
else if(drag.mode==="rotate"&&drag.moved<=4){sel=pick(p[0],p[1]);fillForm();info()}
drag=null;cv.classList.remove("grabbing")}
cv.addEventListener("pointerup",up);cv.addEventListener("pointercancel",function(e){ptrs.delete(e.pointerId);drag=null;cv.classList.remove("grabbing");hideHand()});cv.addEventListener("pointerleave",function(){if(!drag&&ptrs.size===0)hideHand()});
cv.addEventListener("wheel",function(e){e.preventDefault();var p=pos(e);zoomAt(p[0],p[1],Math.exp(-e.deltaY*0.0015))},{passive:false});

/* In barycentre mode, editing the bodies moves the barycentre: absorb that jump so the camera stays put. */
function holdCamera(before){if($("follow").value!=="com")return;var c=com();followOffset.x-=c.x-before.x;followOffset.y-=c.y-before.y;followOffset.z-=c.z-before.z}
function addBody(x,y,z,vx,vy,vz){
  var before=com();
  var m=Math.max(+$("m").value||1,0.01);
  var visualRadius=null,presetRadiusUnits=null,definition=activePresetDefinition();
  var sizing=definition&&typeof definition.estimateAddedBodySizing==="function"?definition.estimateAddedBodySizing(m):null;
  if(sizing&&Number.isFinite(sizing.visualRadius)&&sizing.visualRadius>0&&Number.isFinite(sizing.physicalRadiusUnits)&&sizing.physicalRadiusUnits>0){
    visualRadius=sizing.visualRadius;presetRadiusUnits=sizing.physicalRadiusUnits;
  }
  var b=mk(
    $("name").value||"Body "+(uid+1),
    m,x,y,vx,vy,null,z,vz,visualRadius
  );
  if(presetRadiusUnits!==null){
    b.presetAddedBody=true;
    b.presetRadiusUnits=presetRadiusUnits;
    if(activePresetSettings().collision&&activePresetSettings().collision.addedBodyRadiusMode==="physical")b.solidRadius=presetRadiusUnits;
  }
  var priorTrailLength=bodies.reduce(function(max,body){return Math.max(max,body.tr?body.tr.length:0)},0);
  bodies.push(b);
  holdCamera(before);
  var c=com();
  var trailAnchor=[x,y,z,c.x,c.y,c.z];
  b.tr=Array.from({length:Math.max(1,priorTrailLength)},function(){return trailAnchor.slice()});
  sel=b;
  accOK=false;
  if($("follow").value==="sel"){
    followOffset={x:0,y:0,z:0};
    view.cx=b.x;view.cy=b.y;view.cz=b.z;
  }
  fillForm();
  info();
}
$("readme").onclick=function(){$("readmeDialog").showModal()};
$("closeReadme").onclick=function(){$("readmeDialog").close()};
$("readmeDialog").addEventListener("click",function(e){if(e.target===$("readmeDialog"))$("readmeDialog").close()});
$("zeroMomentum").onclick=function(){
 var settings=activePhysicsSettings(),model=window.GravityPhysicsModels[settings.model];
 if(!model||typeof model.removeBulkVelocity!=="function")return;
 if(!model.removeBulkVelocity(bodies))return;
 clearTrailHistory();accOK=false;if(sel)fillForm();info();
};
$("add").onclick=function(){addBody(+$("x").value||0,+$("y").value||0,+$("z").value||0,+$("vx").value||0,+$("vy").value||0,+$("vz").value||0)};
$("upd").onclick=function(){if(!sel)return;
var before=com(),oldMass=sel.m,moved=false,massChanged=false;
/* Apply only the boxes the user changed: the others still hold values from when the body was selected. */
function edited(k){return $(k).value!==filled[k]}
if(edited("m")){sel.m=Math.max(+$("m").value||1,0.01);massChanged=sel.m!==oldMass;var grow=Math.cbrt(sel.m/oldMass);["solidRadius","visualRadius","presetRadiusUnits"].forEach(function(key){if(sel[key]!=null)sel[key]*=grow})}
if(edited("name"))sel.name=$("name").value;
["x","y","z"].forEach(function(k){if(edited(k)){sel[k]=+$(k).value||0;moved=true}});
["vx","vy","vz"].forEach(function(k){if(edited(k))sel[k]=+$(k).value||0});
/* Preserve old samples. Insert one synchronized state at the edit instant and
   split any path whose body or camera reference frame jumps. */
accOK=false;holdCamera(before);
if(moved&&$("follow").value==="sel"){
 followOffset={x:0,y:0,z:0};
 view.cx=sel.x;view.cy=sel.y;view.cz=sel.z;
}
if(moved||massChanged){
 var breakAt=sel.tr.length;
 if(moved)(sel.trailBreaks||(sel.trailBreaks=[])).push(breakAt);
 comTrailBreaks.push(breakAt);
 recordTrailSamples();
}
fillForm();info()};
$("del").onclick=function(){if(!sel)return;var before=com();bodies=bodies.filter(function(b){return b!==sel});holdCamera(before);sel=null;accOK=false;info()};
$("bodyScale").oninput=function(){bodySizeScale=+this.value;$("bodyScaleVal").textContent=bodySizeScale.toFixed(1)+"×"};
$("speed").oninput=syncSpeedUI;
$("play").onclick=function(){running=!running;$("play").textContent=running?"Pause":"Play"};
$("step").onclick=function(){running=false;$("play").textContent="Play";step();collide();info()};
$("reset").onclick=function(){load(pre.value)};
$("zin").onclick=function(){zoomAt(W/2,H/2,1.4)};$("zout").onclick=function(){zoomAt(W/2,H/2,1/1.4)};$("fit").onclick=function(){$("follow").value="none";fit()};
$("follow").onchange=function(){followed=null;if(this.value==="com"){/* keep the current view, then travel with the barycentre */var c=com();followOffset={x:view.cx-c.x,y:view.cy-c.y,z:view.cz-c.z}}else if(this.value==="sel")followOffset={x:0,y:0,z:0}};
$("camYaw").oninput=function(){setCamera(+this.value,camera.pitch,camera.roll)};$("camPitch").oninput=function(){setCamera(camera.yaw,+this.value,camera.roll)};$("camRoll").oninput=function(){setCamera(camera.yaw,camera.pitch,+this.value)};
$("topView").onclick=function(){resetCamera(true)};$("resetCamera").onclick=function(){resetCamera(false)};$("clearTrails").onclick=function(){clearTrailHistory()};
$("place").onchange=function(){cv.className=this.checked?"place":""};
$("theme").onclick=function(){nebulaOn=!nebulaOn};
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",colors);
document.addEventListener("keydown",function(e){if(/INPUT|SELECT|TEXTAREA/.test(e.target.tagName))return;if(e.code==="Space"){e.preventDefault();$("play").click()}else if(e.key==="f")$("fit").click()});
window.addEventListener("resize",function(){resize()});
var resizeQueued=false;new ResizeObserver(function(){if(resizeQueued)return;resizeQueued=true;requestAnimationFrame(function(){resizeQueued=false;resize()})}).observe(cv);

colors();resize();syncCameraUI();syncSpeedUI();load(pre.value);requestAnimationFrame(loop);
})();