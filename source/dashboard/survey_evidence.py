"""Summarize all companion records; map limits never limit statistical totals."""
import json, math
from collections import Counter, defaultdict

def miles(a,b):
    x,y=map(math.radians,(a['lat'],b['lat']))
    h=math.sin((y-x)/2)**2+math.cos(x)*math.cos(y)*math.sin(math.radians(b['lon']-a['lon'])/2)**2
    return 3958.7613*2*math.asin(math.sqrt(min(1,max(0,h))))

def precise(p,observed):
    return bool(p and 0<=observed-p['time']<=120 and p.get('source')=='phone_gps'
                and 0<=p.get('accuracy_m',float('inf'))<=100)

def coverage_position(p,observed):
    """RF determines coverage; the saved travelling fix determines placement quality."""
    if not p or not all(type(p.get(k)) in (int,float) and math.isfinite(p[k]) for k in ('lat','lon','time')):
        return None
    if not (p['time']>0 and -90<=p['lat']<=90 and -180<=p['lon']<=180 and (p['lat']!=0 or p['lon']!=0)
            and -15<=observed-p['time']<=86400):return None
    accuracy=p.get('accuracy_m')
    quality='precise' if (p.get('source')=='phone_gps' and abs(observed-p['time'])<=15
        and type(accuracy) in (int,float) and math.isfinite(accuracy) and 0<=accuracy<=100) else 'approximate'
    if p['time']>observed and quality!='precise':return None
    return dict(lat=p['lat'],lon=p['lon'],location_quality=quality,fix_age_seconds=observed-p['time'],accuracy_m=p.get('accuracy_m'))

def reception_identity(e):
    return (e['source'],e['sender'],e['packet_id'],e['channel'],e.get('rx_time',e['time']))

def reception_channel_kind(e):
    return e.get('channel_kind','hash' if e.get('encrypted') is True else 'slot')

def reception_hops(e):
    """A zero start value without a decoded packet bitfield is ambiguous."""
    start,limit=e.get('hop_start'),e.get('hop_limit')
    if type(start) is int and type(limit) is int and 0<=limit<=start<=7:
        if start>0 or (e.get('hop_start_known') is True and e.get('encrypted') is False):return start-limit
    return None

def current_reception(e):
    """Cached NodeInfo, Internet traffic and local sends never validate cells."""
    try:
        at=e.get('rx_time',e['time']);recorded=e['time']
        return (e.get('kind')=='reception' and e.get('via_mqtt') is False
            and e.get('transport',0) in (0,1,2,3,4) and e['sender']!=e['source']
            and 0<e['sender']<0xffffffff and 0<e['source']<0xffffffff and 0<e['packet_id']<=0xffffffff
            and type(at) is int and type(recorded) is int and at>0 and 0<=recorded-at<=120)
    except (KeyError,TypeError):return False

class ReceptionCells:
    """Observed receive locations in the exact configured regional grids.

    One real RF reception is sufficient. There is no signal threshold, inference
    about the sender's location, or claim of bidirectional communication.
    """
    def __init__(self,areas,cutoff=None,started_at=None):
        self.areas=areas or {};self.cutoff=cutoff;self.current={};self.old={};self.seen=set()
        self.boundary_ambiguous=0;self.located_receptions=0;self.pre_session=0;self.started_at=started_at

    def add(self,e,point=None):
        if not current_reception(e):return
        identity=reception_identity(e)
        if identity in self.seen:return
        self.seen.add(identity)
        at=e.get('rx_time',e['time'])
        started=e.get('session_started_at',self.started_at)
        if started is not None and at<math.floor(started):
            self.pre_session+=1;return
        point=coverage_position(e.get('position'),at) if point is None else point
        if not point or point['location_quality']!='precise':return
        lat,lon=point['lat'],point['lon'];accuracy=point['accuracy_m'];placed=False;ambiguous=False
        for area_id,area in self.areas.items():
            min_lat,max_lat,min_lon,max_lon=area['bounds']
            parts=area.get('parts',(area['bounds'],))
            if not any(s<=lat<n and w<=lon<east for s,n,w,east in parts):continue
            lat_step=area['cell_miles']/69.0
            lon_step=area['cell_miles']/(69.0*math.cos(math.radians((min_lat+max_lat)/2)))
            ix=math.floor((lon-min_lon)/lon_step);iy=math.floor((lat-min_lat)/lat_step)
            south=min_lat+iy*lat_step;north=min(max_lat,south+lat_step)
            west=min_lon+ix*lon_step;east=min(max_lon,west+lon_step)
            clipped=[]
            for s,n,w,right in parts:
                low,high,left,right=max(s,south),min(n,north),max(w,west),min(right,east)
                if low<high and left<right:clipped.append([[low,left],[high,right]])
            # Include possible vehicle movement between the GPS fix and RF receipt
            # using the same 120 mph plausibility bound as route reconstruction.
            # A circle crossing a grid boundary cannot identify a single cell.
            uncertainty=accuracy+abs(point['fix_age_seconds'])*53.6448
            lat_radius=uncertainty/111195.0802
            lon_radius=uncertainty/(111195.0802*max(.001,math.cos(math.radians(lat))))
            if not any(a[0]<=lat-lat_radius and lat+lat_radius<=b[0]
                       and a[1]<=lon-lon_radius and lon+lon_radius<=b[1] for a,b in clipped):
                ambiguous=True;continue
            buckets=self.old if self.cutoff is not None and at<self.cutoff else self.current
            key=(area_id,ix,iy)
            cell=buckets.setdefault(key,dict(area_id=area_id,id=f'{ix}:{iy}',bounds=[[south,west],[north,east]],
                display_bounds=clipped,status='RECEIVED',cell_miles=area['cell_miles'],samples=0,
                senders=set(),receivers=set(),channels=set(),channel_contexts=set(),first_seen=at,last_seen=at,
                rssi_total=0.,rssi_samples=0,snr_total=0.,snr_samples=0))
            cell['samples']+=1;cell['senders'].add(e['sender']);cell['receivers'].add(e['source'])
            cell['channels'].add(e['channel']);cell['channel_contexts'].add((reception_channel_kind(e),e['channel']))
            cell['first_seen']=min(cell['first_seen'],at);cell['last_seen']=max(cell['last_seen'],at)
            for field in ('rssi','snr'):
                value=e.get(field)
                if type(value) in (int,float) and math.isfinite(value):
                    cell[field+'_total']+=value;cell[field+'_samples']+=1
            placed=True
        self.located_receptions+=int(placed)
        self.boundary_ambiguous+=int(ambiguous and not placed)
        return ambiguous and not placed

    def result(self):
        def finish(cells,status):
            result=[]
            for key,c in sorted(cells.items()):
                value={k:v for k,v in c.items() if k not in ('rssi_total','rssi_samples','snr_total','snr_samples')}
                value.update(status=status,senders=len(c['senders']),receivers=len(c['receivers']),channels=sorted(c['channels']),
                    channel_contexts=[dict(channel=channel,channel_kind=kind) for kind,channel in sorted(c['channel_contexts'])],
                    avg_rssi=c['rssi_total']/c['rssi_samples'] if c['rssi_samples'] else None,
                    avg_snr=c['snr_total']/c['snr_samples'] if c['snr_samples'] else None)
                result.append(value)
            return result
        return dict(coverage_cells=finish(self.current,'RECEIVED'),stale_cells=finish(self.old,'STALE'),
            validated_cells=len(self.current),covered_cells_by_area=dict(Counter(k[0] for k in self.current)),
            boundary_ambiguous_receptions=self.boundary_ambiguous,cell_located_receptions=self.located_receptions,
            pre_session_receptions=self.pre_session)

def aggregate_reception_cells(events,areas,cutoff=None):
    cells=ReceptionCells(areas,cutoff)
    for event in events:cells.add(event)
    return cells.result()

def summarize(rows,total,areas=None,started_at=None):
    counts=Counter(); outcomes=Counter(); traces={}; previous={}; fixes=set()
    routes=defaultdict(list); segments={}; distance=0.; gaps=0; rejected=0
    heard=set(); receivers=set();channels=Counter(); evidence=[]; rx_seen=set(); covered_locations=set();cells=ReceptionCells(areas,started_at=started_at)
    # A uniform display stride covers the entire trip, not only the tail.
    stride=max(1,math.ceil(total/2000)); displayed=0
    for row in rows:
        e=json.loads(row['body']);kind=e['kind'];counts[kind]+=1
        p=e.get('position');source=e['source'];at=e.get('requested_at',e['time'])
        if kind=='trace':
            key=(source,e['channel'],e['packet_id'],e['requested_at'])
            rank={'requested':0,'stopped':1,'transport_error':1,'routing_error':1,'timeout':1,'success':2,'late_success':2}
            if key not in traces or rank[e['status']]>rank[traces[key]['status']]:traces[key]=e
        elif kind=='reception':
            if not current_reception(e):counts['excluded_receptions']+=1;continue
            key=reception_identity(e)
            if key in rx_seen:continue
            rx_seen.add(key);heard.add(e['sender']);receivers.add(source);channels[e['channel']]+=1
            point=coverage_position(p,e.get('rx_time',e['time']))
            cell_ambiguous=bool(cells.add(e,point))
            hops=reception_hops(e)
            counts['unknown_hops_receptions' if hops is None else 'direct_receptions' if hops==0 else 'relayed_receptions']+=1
            if point:
                counts['covered_'+point['location_quality']]+=1
                covered_locations.add((source,p['time'],p['lat'],p['lon']))
                if len(evidence)<500:
                    evidence.append(dict(point,kind='heard',covered=True,time=e.get('rx_time',e['time']),channel=e['channel'],sender=e['sender'],encrypted=e.get('encrypted'),
                        channel_kind=reception_channel_kind(e),channel_is_hash=reception_channel_kind(e)=='hash',hops_used=hops,cell_ambiguous=cell_ambiguous,
                        cell_excluded_reason='before_session' if started_at is not None and e.get('rx_time',e['time'])<math.floor(started_at) else None))
            else:counts['unlocated_receptions']+=1
        elif kind=='position':
            key=(source,p['time'],p['lat'],p['lon'])
            if key in fixes:counts['repeated_fix']+=1;continue
            fixes.add(key)
            if not precise(p,e['time']):
                counts['approximate_fix']+=1;previous.pop(source,None);segments.pop(source,None);continue
            counts['precise_fix']+=1;old=previous.get(source);join=False
            if old:
                seconds=p['time']-old['time'];d=miles(old,p)
                join=0<seconds<=120 and d*3600/seconds<=120
                if join:
                    # Ignore movement smaller than the combined reported uncertainty.
                    if d*1609.344>old.get('accuracy_m',0)+p.get('accuracy_m',0):distance+=d
                else:gaps+=1;rejected+=int(seconds>0 and d*3600/seconds>120)
            if not join or source not in segments:
                segments[source]=[];routes[source].append(segments[source])
            displayed+=1
            if not segments[source] or displayed%stride==0:segments[source].append([p['lat'],p['lon']])
            previous[source]=p
    ordered=sorted(traces.values(),key=lambda e:e['requested_at'],reverse=True)
    destinations=set();located=0;tested=set();by_channel=defaultdict(Counter)
    for e in ordered:
        status=e['status'];outcomes[status]+=1;destinations.add(e['destination']);by_channel[e['channel']][status]+=1
        p=e.get('position')
        point=coverage_position(p,e['requested_at'])
        if precise(p,e['requested_at']):
            located+=1;tested.add((math.floor(p['lat']*69),math.floor(p['lon']*69*math.cos(math.radians(p['lat'])))))
        if point:
            covered=status in ('success','late_success')
            if covered:covered_locations.add((e['source'],p['time'],p['lat'],p['lon']))
            if len(evidence)<1000:evidence.append(dict(point,kind='reply' if covered else 'no_reply' if status=='timeout' else 'other',covered=covered,time=e['requested_at'],channel=e['channel']))
    replies=outcomes['success']+outcomes['late_success']
    concluded=replies+outcomes['timeout']+outcomes['routing_error']
    cell_summary=cells.result()
    return dict(traces=ordered[:100],trace_count=len(ordered),successes=replies,
        routes=[dict(node_num=n,node=f'Phone survey !{n:08x}',segments=s,samples=sum(len(a) for a in s),simplified=stride>1) for n,s in routes.items()],
        evidence=evidence,coverage_cells=cell_summary['coverage_cells'],receiver_nodes=sorted(receivers),metrics=dict(records=total,position_records=counts['position'],unique_fixes=len(fixes),
          precise_fixes=counts['precise_fix'],approximate_fixes=counts['approximate_fix'],repeated_fixes=counts['repeated_fix'],
          reliable_distance_miles=distance,recording_gaps=gaps,rejected_jumps=rejected,
          requests=len(ordered),replies=replies,late_replies=outcomes['late_success'],no_reply=outcomes['timeout'],
          incomplete=outcomes['requested'],local_failures=outcomes['transport_error']+outcomes['stopped'],routing_errors=outcomes['routing_error'],
          reply_fraction=replies/concluded if concluded else None,small_sample=concluded<20,
          destinations=len(destinations),located_requests=located,approximate_test_cells=len(tested),
          received_packets=len(rx_seen),heard_nodes=len(heard),receptions_by_channel=dict(channels),
          covered_receptions=len(rx_seen),covered_locations=len(covered_locations),
          precise_covered_receptions=counts['covered_precise'],approximate_covered_receptions=counts['covered_approximate'],
          unlocated_receptions=counts['unlocated_receptions'],
          validated_cells=cell_summary['validated_cells'],covered_cells_by_area=cell_summary['covered_cells_by_area'],
          boundary_ambiguous_receptions=cell_summary['boundary_ambiguous_receptions'],cell_located_receptions=cell_summary['cell_located_receptions'],
          pre_session_receptions=cell_summary['pre_session_receptions'],
          direct_receptions=counts['direct_receptions'],relayed_receptions=counts['relayed_receptions'],unknown_hops_receptions=counts['unknown_hops_receptions'],
          excluded_receptions=counts['excluded_receptions'],
          outcomes_by_channel={c:dict(v) for c,v in by_channel.items()},all_records_included=True,
          note='Reception cells show where the travelling radio heard RF, including encrypted packets; relays may be involved. They do not prove direct or two-way delivery. A matched phone GPS fix within 15 seconds and 100 m accuracy is required. Reported accuracy plus possible movement between the fix and packet must fit inside the cell. Approximate locations remain visible but do not validate cells. Receptions without usable coordinates still count. Tracks and historical traceroute results do not validate reception cells. Map points and historical request table are limited; totals include all retained records.'))
