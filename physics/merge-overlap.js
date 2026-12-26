(function(root){
"use strict";
var models=root.GravityCollisionModels||(root.GravityCollisionModels=Object.create(null));
models.mergeOverlap={resolve:function(q){
var bodies=q.bodies,selected=q.selected,followed=q.followed,scale=q.massRadiusScale;
if(!Number.isFinite(scale)||scale<0)throw new Error("Collision mass-radius scale must be non-negative.");
var changed=false,i,j,a,b,d,M,swap;
function radius(body){return body.solidRadius!=null?body.solidRadius:scale*Math.cbrt(body.m)}
function join(x,y){return Math.cbrt(x*x*x+y*y*y)}
/* Equal-volume merge for any radius stored on either body. Call before the masses change. */
function combineRadii(a,b,M){
 var solid=a.solidRadius!=null||b.solidRadius!=null?join(radius(a),radius(b)):null;
 if(a.visualRadius!=null||b.visualRadius!=null)a.visualRadius=join(a.visualRadius!=null?a.visualRadius:1.8*Math.cbrt(a.m),b.visualRadius!=null?b.visualRadius:1.8*Math.cbrt(b.m));
 if(a.presetRadiusUnits!=null){var other=b.solidRadius!=null?b.solidRadius:b.presetRadiusUnits;a.presetRadiusUnits=solid!=null?solid:other!=null?join(a.presetRadiusUnits,other):a.presetRadiusUnits*Math.cbrt(M/a.m)}
 if(solid!=null)a.solidRadius=solid;
}
for(i=0;i<bodies.length;i++){for(j=i+1;j<bodies.length;j++){a=bodies[i];b=bodies[j];d=Math.hypot(a.x-b.x,a.y-b.y,a.z-b.z);
if(d<radius(a)+radius(b)){if(b.m>a.m){swap=a;a=b;b=swap}M=a.m+b.m;
combineRadii(a,b,M);
a.vx=(a.m*a.vx+b.m*b.vx)/M;a.vy=(a.m*a.vy+b.m*b.vy)/M;a.vz=(a.m*a.vz+b.m*b.vz)/M;
a.x=(a.m*a.x+b.m*b.x)/M;a.y=(a.m*a.y+b.m*b.y)/M;a.z=(a.m*a.z+b.m*b.z)/M;a.m=M;
if(selected===b)selected=a;if(followed===b)followed=a;var removeIndex=bodies.indexOf(b);if(removeIndex!==-1)bodies.splice(removeIndex,1);changed=true;i=-1;break;
}}}
return{bodies:bodies,selected:selected,followed:followed,changed:changed};
}};
})(window);
