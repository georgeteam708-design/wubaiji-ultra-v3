#include "show_package.hpp"
#include "core/math_types.hpp"
#include <nlohmann/json.hpp>
#include <algorithm>
#include <cmath>
#include <fstream>
#include <set>
#include <stdexcept>
namespace e3d::formats {
namespace {
using J=nlohmann::json;
[[noreturn]] void fail(const std::string& s){throw std::runtime_error("show-package: "+s);}
void fields(const J& j,std::initializer_list<const char*> names){
 if(!j.is_object()) fail("expected object");
 for(auto i=j.begin();i!=j.end();++i){bool found=false;for(auto n:names)if(i.key()==n)found=true;if(!found)fail("unsupported field: "+i.key());}
}
std::string str(const J& j){if(!j.is_string())fail("expected string");auto s=j.get<std::string>();if(s.empty()||s.size()>240)fail("string length");return s;}
std::int64_t integer(const J& j,std::int64_t lo,std::int64_t hi){if(!j.is_number_integer())fail("expected integer");if(j.is_number_unsigned()&&j.get<std::uint64_t>()>static_cast<std::uint64_t>(hi))fail("integer range");auto v=j.get<std::int64_t>();if(v<lo||v>hi)fail("integer range");return v;}
double number(const J& j,double lo,double hi){if(!j.is_number())fail("expected number");double v=j.get<double>();if(!std::isfinite(v)||v<lo||v>hi)fail("nonfinite or out of range");return v;}
Vec3 vec(const J& j,double lo=-100000,double hi=100000){if(!j.is_array()||j.size()!=3)fail("expected vec3");return {number(j[0],lo,hi),number(j[1],lo,hi),number(j[2],lo,hi)};}
bool boolean(const J& j){if(!j.is_boolean())fail("expected boolean");return j.get<bool>();}
void array(const J& j,std::size_t& budget){if(!j.is_array()||j.size()>budget)fail("record limit");budget-=j.size();}
void id(const std::string& s,std::set<std::string>& ids){for(unsigned char c:s)if(!((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-'||c=='.'))fail("invalid id");if(!ids.insert(s).second)fail("duplicate id");}
Vec3 mix(Vec3 a,Vec3 b,double t){for(int c=0;c<3;++c)a[c]+=(b[c]-a[c])*t;return a;}

struct SampleClock {
 std::int64_t tick;
 double fraction;
};

SampleClock sample_clock(Time time, std::uint32_t rate) {
 (void)time.seconds();
 const auto whole=time.ticks/time.rate;
 if(whole>86400)return {INT64_MAX,0.0};
 const auto tail=static_cast<std::uint64_t>(time.ticks%time.rate)*rate;
 return {whole*rate+static_cast<std::int64_t>(tail/time.rate),static_cast<double>(tail%time.rate)/time.rate};
}

DronePoint sample_drone(const Drone& drone, SampleClock time, std::uint32_t rate) {
 const auto& keys=drone.keys;
 const auto next=std::upper_bound(keys.begin(),keys.end(),time.tick,
                                 [](std::int64_t value,const Key& key){return value<key.tick;});
 const Key& left=next==keys.begin()?keys.front():*(next-1);
 const Key& right=next==keys.begin()||next==keys.end()?left:*next;
 const double alpha=drone.step||&left==&right?0.0:
     (static_cast<double>(time.tick-left.tick)+time.fraction)/static_cast<double>(right.tick-left.tick);
 Vec3 vel{};
 if(!drone.step&&&left!=&right&&right.tick>left.tick&&rate>0){
  const double inv_dt=static_cast<double>(rate)/static_cast<double>(right.tick-left.tick);
  for(int c=0;c<3;++c)vel[c]=(right.position[c]-left.position[c])*inv_dt;
 }
 double yaw=left.yaw;
 bool has_yaw=left.has_yaw||right.has_yaw;
 if(has_yaw&&!drone.step&&&left!=&right)yaw=left.yaw+(right.yaw-left.yaw)*alpha;
 return {mix(left.position,right.position,alpha),mix(left.emission,right.emission,alpha),drone.radius,vel,yaw,has_yaw};
}

std::uint32_t random(std::uint32_t& x){x^=x<<13;x^=x>>17;x^=x<<5;return x;}
std::vector<std::uint8_t> asset(const std::filesystem::path& root,const std::string& name,std::size_t max){
 if(name.find('\\')!=std::string::npos||name.find(':')!=std::string::npos||name.find('%')!=std::string::npos||name.find('\0')!=std::string::npos)fail("nonlocal resource");
 const std::filesystem::path rel=e3d::dx12::path_from_utf8(name);if(rel.is_absolute()||rel.has_root_path())fail("absolute resource");for(auto& p:rel)if(p==".."||p==".")fail("resource traversal");
 auto base=std::filesystem::canonical(root), path=std::filesystem::canonical(base/rel);
 auto b=base.begin(),p=path.begin();for(;b!=base.end();++b,++p)if(p==path.end()||*p!=*b)fail("resource escapes root");
 if(!std::filesystem::is_regular_file(path))fail("resource not regular file");
 auto n=std::filesystem::file_size(path);if(n==0||n>max)fail("asset size");
 std::ifstream f(path,std::ios::binary);std::vector<std::uint8_t> bytes(static_cast<std::size_t>(n));if(!f.read(reinterpret_cast<char*>(bytes.data()),static_cast<std::streamsize>(n))||f.peek()!=EOF)fail("asset changed/truncated");return bytes;
}
}
double Time::seconds()const{if(!rate||rate>1000000000||ticks<0||ticks>9007199254740991LL)fail("invalid time");return static_cast<double>(ticks)/rate;}
std::shared_ptr<const Package> parse(std::string_view text,const std::filesystem::path& root,Limits limit){
 if(text.empty()||text.size()>limit.json_bytes)fail("JSON size");
 std::vector<std::set<std::string>> names;
 auto callback=[&](int depth,J::parse_event_t event,J& value){
  if(limit.cancelled&&limit.cancelled(limit.cancellation_context))fail("parse cancelled");
  if(depth>32)fail("JSON nesting limit");
  if(event==J::parse_event_t::object_start)names.emplace_back();
  if(event==J::parse_event_t::key&&!names.back().insert(value.get<std::string>()).second)fail("duplicate JSON key");
  if(event==J::parse_event_t::object_end)names.pop_back();
  return true;
 };
 auto j=J::parse(text.begin(),text.end(),callback);
 fields(j,{"format","version","timebase","duration","coordinates","color","tracks","textures","surfaces"});
 if(str(j.at("format"))!="e3d.visual"||str(j.at("version"))!="1.0")fail("unsupported format/version");
 if(str(j.at("coordinates"))!="RH_Y_UP_METERS"||str(j.at("color"))!="LINEAR_BT709")fail("unsupported coordinates/color");
 auto out=std::make_shared<Package>();out->rate_=static_cast<std::uint32_t>(integer(j.at("timebase"),1,1000000000));out->duration_=integer(j.at("duration"),1,9007199254740991LL);
 if(static_cast<double>(out->duration_)/out->rate_>86400)fail("duration exceeds 24h");
 if(limit.drones_only&&(!j.at("textures").empty()||!j.at("surfaces").empty()))fail("unexpected drone package resources");
 auto tick=[&](const J& v){return integer(v,0,out->duration_-1);};
 std::size_t records=limit.records, particles=limit.particles;std::set<std::string> ids,texture_ids;
 array(j.at("tracks"),records);
 for(auto& t:j.at("tracks")){
  if(limit.cancelled&&limit.cancelled(limit.cancellation_context))fail("parse cancelled");
  auto kind=str(t.at("kind"));auto name=str(t.at("id"));id(name,ids);
  if(limit.drones_only&&kind!="drone")fail("unexpected drone package track kind");
  if(kind=="drone"){
   fields(t,{"id","kind","interpolation","keys","radius"});Drone d;d.id=name;d.radius=number(t.at("radius"),0.00001,100);auto mode=str(t.at("interpolation"));if(mode!="STEP"&&mode!="LINEAR")fail("unsupported interpolation");d.step=mode=="STEP";array(t.at("keys"),records);std::int64_t last=-1;
   for(auto& k:t.at("keys")){fields(k,{"tick","position","emission","yaw"});Key v;v.tick=tick(k.at("tick"));if(v.tick<=last)fail("unordered keys");last=v.tick;v.position=vec(k.at("position"));v.emission=vec(k.at("emission"),0,65504);if(k.contains("yaw")&&!k.at("yaw").is_null()){v.yaw=number(k.at("yaw"),-360000,360000);v.has_yaw=true;}d.keys.push_back(v);}if(d.keys.empty())fail("empty keys");out->drones_.push_back(std::move(d));
  }else if(kind=="laser"){
   fields(t,{"id","kind","frames","radius"});Laser l;l.id=name;l.radius=number(t.at("radius"),0.00001,100);array(t.at("frames"),records);std::int64_t last=-1;
   for(auto& f:t.at("frames")){fields(f,{"tick","points"});LaserFrame frame;frame.tick=tick(f.at("tick"));if(frame.tick<=last)fail("unordered frames");last=frame.tick;array(f.at("points"),records);
    for(auto& p:f.at("points")){fields(p,{"position","emission","blank"});frame.points.push_back({vec(p.at("position")),vec(p.at("emission"),0,65504),boolean(p.at("blank"))});}l.frames.push_back(std::move(frame));}if(l.frames.empty())fail("empty laser");out->lasers_.push_back(std::move(l));
  }else if(kind=="firework_visual"){
   fields(t,{"id","kind","events"});array(t.at("events"),records);std::set<std::string> event_ids;
   for(auto& e:t.at("events")){fields(e,{"id","start","duration","origin","velocity","acceleration","emission","radius","spread","trail_seconds","seed","count","pattern","color_end","drag","glitter","smoke_density","flash_intensity","sub_burst_count","sub_burst_delay","ring_axis","strobe_hz"});Burst b;auto event_id=str(e.at("id"));id(event_id,event_ids);b.id=name+"/"+event_id;if(!ids.insert(b.id).second)fail("duplicate event");b.start=tick(e.at("start"));b.duration=integer(e.at("duration"),1,out->duration_-b.start);b.origin=vec(e.at("origin"));b.velocity=vec(e.at("velocity"),-1000,1000);b.acceleration=vec(e.at("acceleration"),-1000,1000);b.emission=vec(e.at("emission"),0,65504);b.radius=number(e.at("radius"),0.00001,100);b.spread=number(e.at("spread"),0,1000);b.trail_seconds=number(e.at("trail_seconds"),0,10);b.seed=static_cast<std::uint32_t>(integer(e.at("seed"),1,4294967295LL));b.count=static_cast<std::uint32_t>(integer(e.at("count"),1,100000));if(b.count>particles)fail("particle budget");particles-=b.count;
    if(e.contains("pattern")&&!e.at("pattern").is_null())b.pattern=str(e.at("pattern"));
    if(e.contains("color_end")&&!e.at("color_end").is_null()){b.color_end=vec(e.at("color_end"),0,65504);b.has_color_end=true;}
    if(e.contains("drag")&&!e.at("drag").is_null())b.drag=number(e.at("drag"),0,20);
    if(e.contains("glitter")&&!e.at("glitter").is_null())b.glitter=e.at("glitter").is_boolean()?(boolean(e.at("glitter"))?1.0:0.0):number(e.at("glitter"),0,10);
    if(e.contains("smoke_density")&&!e.at("smoke_density").is_null())b.smoke_density=number(e.at("smoke_density"),0,5);
    if(e.contains("flash_intensity")&&!e.at("flash_intensity").is_null())b.flash_intensity=number(e.at("flash_intensity"),0,50);
    if(e.contains("sub_burst_count")&&!e.at("sub_burst_count").is_null())b.sub_burst_count=static_cast<std::uint32_t>(integer(e.at("sub_burst_count"),0,32));
    if(e.contains("sub_burst_delay")&&!e.at("sub_burst_delay").is_null())b.sub_burst_delay=number(e.at("sub_burst_delay"),0,20);
    if(e.contains("ring_axis")&&!e.at("ring_axis").is_null())b.ring_axis=vec(e.at("ring_axis"),-1000,1000);
    if(e.contains("strobe_hz")&&!e.at("strobe_hz").is_null())b.strobe_hz=number(e.at("strobe_hz"),0,120);
    out->bursts_.push_back(std::move(b));}
  }else fail("unsupported track kind");
 }
 array(j.at("textures"),records);std::size_t remaining=limit.total_asset_bytes;
 for(auto& t:j.at("textures")){fields(t,{"id","path","role","color_space"});Texture a;a.id=str(t.at("id"));id(a.id,texture_ids);a.path=str(t.at("path"));a.role=str(t.at("role"));a.color_space=str(t.at("color_space"));if(a.role!="base_color"&&a.role!="normal"&&a.role!="roughness")fail("unsupported texture role");if((a.role=="base_color"&&a.color_space!="SRGB")||(a.role!="base_color"&&a.color_space!="LINEAR"))fail("texture color space mismatch");a.bytes=asset(root,a.path,std::min(remaining,limit.asset_bytes));remaining-=a.bytes.size();out->textures_.push_back(std::move(a));}
 array(j.at("surfaces"),records);for(auto& s:j.at("surfaces")){fields(s,{"id","texture","projection","origin","extent","wetness_response"});Surface v;v.id=str(s.at("id"));id(v.id,ids);v.texture=str(s.at("texture"));if(!texture_ids.count(v.texture))fail("missing texture id");v.projection=str(s.at("projection"));if(v.projection!="plane_xz"&&v.projection!="equirectangular")fail("unsupported projection");v.origin=vec(s.at("origin"));v.extent=vec(s.at("extent"),0.00001,100000);v.wetness_response=number(s.at("wetness_response"),0,1);out->surfaces_.push_back(v);}
 // Compile exact occupancy once, bounded by the already validated authored record
 // count. No particle positions, per-frame simulation, or renderer work is needed.
 struct Delta {std::int64_t tick,drones,lasers,fireworks;};
 std::vector<Delta> changes;
 if(!out->drones_.empty()){
  const auto count=static_cast<std::int64_t>(out->drones_.size());
  changes.push_back({0,count,0,0});changes.push_back({out->duration_,-count,0,0});
 }
 for(const auto& laser:out->lasers_){
  std::int64_t previous=0;
  for(const auto& frame:laser.frames){
   std::int64_t count=0;
   for(std::size_t i=1;i<frame.points.size();++i)if(!frame.points[i].blank)++count;
   if(count!=previous)changes.push_back({frame.tick,0,count-previous,0});
   previous=count;
  }
  if(previous)changes.push_back({out->duration_,0,-previous,0});
 }
 for(const auto& burst:out->bursts_){
  changes.push_back({burst.start,0,0,burst.count});
  changes.push_back({burst.start+burst.duration,0,0,-static_cast<std::int64_t>(burst.count)});
 }
 std::sort(changes.begin(),changes.end(),[](const Delta& a,const Delta& b){return a.tick<b.tick;});
 std::int64_t drones=0,lasers=0,fireworks=0;
 for(std::size_t i=0;i<changes.size();){
  const auto change_tick=changes[i].tick;
  const auto old_drones=drones,old_lasers=lasers,old_fireworks=fireworks;
  do{drones+=changes[i].drones;lasers+=changes[i].lasers;fireworks+=changes[i].fireworks;++i;}
  while(i<changes.size()&&changes[i].tick==change_tick);
  if(drones!=old_drones||lasers!=old_lasers||fireworks!=old_fireworks)
   out->output_changes_.push_back({change_tick,{static_cast<std::uint32_t>(drones),static_cast<std::uint32_t>(lasers),static_cast<std::uint32_t>(fireworks)}});
 }
 return out;
}
void Package::visit_drone_points(Time time, void* user, void (*emit)(void*, const DronePoint&)) const {
 const auto clock=sample_clock(time,rate_);
 if(clock.tick>=duration_)return;
 for(const auto& drone:drones_)emit(user,sample_drone(drone,clock,rate_));
}

VisualFrame Package::evaluate(Time time)const{
 VisualFrame out;
 // Rescale integer part without floating-point boundary drift or overflowing ticks*rate.
 const auto clock=sample_clock(time,rate_);
 const auto floor_tick=clock.tick;
 if(floor_tick>=duration_)return out;
 const double sub_tick=clock.fraction;

 for(const auto& drone:drones_) {
  const auto point=sample_drone(drone,clock,rate_);
  out.drones.push_back({drone.id,point.position,point.emission,point.radius});
 }
 for(const auto& l:lasers_){auto f=std::upper_bound(l.frames.begin(),l.frames.end(),floor_tick,[](std::int64_t v,const LaserFrame& k){return v<k.tick;});if(f==l.frames.begin())continue;--f;for(std::size_t i=1;i<f->points.size();++i){const auto& p=f->points[i];if(!p.blank){Segment seg{l.id+"/"+std::to_string(i),f->points[i-1].position,p.position,p.emission,l.radius};seg.emission_from=f->points[i-1].emission;seg.has_emission_from=true;out.lasers.push_back(std::move(seg));}}}
 for(const auto& b:bursts_){
  // Event boundaries are integral package ticks, so floor_tick decides the exact
  // half-open interval. Floating age can round up to duration for valid rational
  // samples immediately before the end; use it only for particle trajectories.
  if(floor_tick<b.start||floor_tick-b.start>=b.duration)continue;
  double age=(static_cast<double>(floor_tick-b.start)+sub_tick)/rate_;std::uint32_t state=b.seed;for(std::uint32_t i=0;i<b.count;++i){Vec3 vel=b.velocity;for(auto& v:vel)v+=b.spread*(static_cast<double>(random(state))/4294967295.0*2-1);auto position=[&](double a){Vec3 p=b.origin;for(int c=0;c<3;++c)p[c]+=vel[c]*a+0.5*b.acceleration[c]*a*a;return p;};out.fireworks.push_back({b.id+"/"+std::to_string(i),position(age),position(std::max(0.0,age-b.trail_seconds)),b.emission,b.radius});}}
 return out;
}
}
