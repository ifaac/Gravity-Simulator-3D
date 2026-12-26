(function(root){
"use strict";
var models=root.GravityPhysicsModels||(root.GravityPhysicsModels=Object.create(null));
var sx=new Float64Array(0),sy=new Float64Array(0),sz=new Float64Array(0),cx=new Float64Array(0),cy=new Float64Array(0),cz=new Float64Array(0);
function add(sum,corr,i,v){var a=v-corr[i],n=sum[i]+a;corr[i]=(n-sum[i])-a;sum[i]=n}
/* Kahan compensated sums for Newtonian centre and total-momentum operations. */
function totalMoments(bodies){
 var mass={sum:0,c:0},x={sum:0,c:0},y={sum:0,c:0},z={sum:0,c:0};
 var px={sum:0,c:0},py={sum:0,c:0},pz={sum:0,c:0};
 function put(target,value){var a=value-target.c,n=target.sum+a;target.c=(n-target.sum)-a;target.sum=n}
 bodies.forEach(function(b){
  put(mass,b.m);put(x,b.m*b.x);put(y,b.m*b.y);put(z,b.m*b.z);
  put(px,b.m*b.vx);put(py,b.m*b.vy);put(pz,b.m*b.vz);
 });
 return {mass:mass.sum,x:x.sum,y:y.sum,z:z.sum,px:px.sum,py:py.sum,pz:pz.sum};
}
models.newtonian={
centerOfMass:function(bodies){
 var q=totalMoments(bodies),M=q.mass;
 return M?{x:q.x/M,y:q.y/M,z:q.z/M}:{x:0,y:0,z:0};
},
removeBulkVelocity:function(bodies){
 var q=totalMoments(bodies),M=q.mass;if(!(M>0))return false;
 var vx=q.px/M,vy=q.py/M,vz=q.pz/M;
 bodies.forEach(function(b){b.vx-=vx;b.vy-=vy;b.vz-=vz});
 return true;
},
createCircularOrbit:function(q){
 if(!(q.radius>0)||!Number.isFinite(q.radius)||!Number.isFinite(q.G))throw new Error("Invalid circular-orbit parameters.");
 var v=Math.sqrt(q.G*q.center.m/q.radius);
 return q.mk(q.name,q.mass,q.center.x+q.radius*Math.cos(q.angle),q.center.y+q.radius*Math.sin(q.angle),
  q.center.vx-v*Math.sin(q.angle),q.center.vy+v*Math.cos(q.angle),q.hue,q.center.z,q.center.vz);
},
computeAccelerations:function(q){
var b=q.bodies,n=b.length,i,j,a,c,dx,dy,dz,d2,f,G=q.G,soft=q.softening;
if(!Number.isFinite(G)||!Number.isFinite(soft)||soft<0)throw new Error("Newtonian model needs finite G and non-negative softening.");
if(sx.length!==n){sx=new Float64Array(n);sy=new Float64Array(n);sz=new Float64Array(n);cx=new Float64Array(n);cy=new Float64Array(n);cz=new Float64Array(n)}
else{sx.fill(0);sy.fill(0);sz.fill(0);cx.fill(0);cy.fill(0);cz.fill(0)}
for(i=0;i<n;i++){a=b[i];for(j=i+1;j<n;j++){c=b[j];dx=c.x-a.x;dy=c.y-a.y;dz=c.z-a.z;d2=dx*dx+dy*dy+dz*dz+soft;if(d2===0)continue;f=G/(d2*Math.sqrt(d2));add(sx,cx,i,c.m*f*dx);add(sy,cy,i,c.m*f*dy);add(sz,cz,i,c.m*f*dz);add(sx,cx,j,-a.m*f*dx);add(sy,cy,j,-a.m*f*dy);add(sz,cz,j,-a.m*f*dz)}}
for(i=0;i<n;i++){b[i].ax=sx[i];b[i].ay=sy[i];b[i].az=sz[i]}
}};
})(window);
