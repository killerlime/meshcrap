"""Synthetic trip evidence; no radios or private coordinates."""
import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'source/dashboard'))
from survey_evidence import summarize,aggregate_reception_cells

AREAS={'test':dict(bounds=(1.,2.,2.,3.),cell_miles=1.)}

def position(at=1000,lat=1.5,accuracy=10):
    return dict(lat=lat,lon=2.5,time=at,source='phone_gps',accuracy_m=accuracy)

def trace(status='requested',channel=0,at=1000):
    return dict(kind='trace',source=1,destination=2,channel=channel,packet_id=3,
                requested_at=at,time=at,status=status,position=position(at))

def reception(**fields):
    return dict(dict(kind='reception',source=1,sender=2,packet_id=3,channel=0,time=1000,rx_time=1000,
        position=position(),via_mqtt=False),**fields)

def report(events):
    return summarize((dict(body=json.dumps(e)) for e in events),len(events),AREAS)

class EvidenceTests(unittest.TestCase):
    def test_whole_trip_and_channel_collision(self):
        events=[trace(),trace('success'),trace('timeout',channel=1)]
        events += [dict(kind='position',source=1,time=1000+i,position=position()) for i in range(5100)]
        r=report(events)
        self.assertEqual((r['trace_count'],r['successes']),(2,1))
        self.assertEqual(r['metrics']['records'],5103)
        self.assertEqual(r['metrics']['unique_fixes'],1)
        self.assertEqual(r['metrics']['repeated_fixes'],5099)

    def test_pending_not_reply_rate_denominator_and_late_reply_wins(self):
        r=report([trace('timeout'),trace('late_success'),trace(at=1100)])
        self.assertEqual(r['metrics']['reply_fraction'],1)
        self.assertEqual(r['metrics']['incomplete'],1)
        self.assertEqual(r['metrics']['late_replies'],1)

    def test_approximate_gps_and_implausible_jump_do_not_make_coverage(self):
        events=[dict(kind='position',source=1,time=t,position=position(t,lat,a))
                for t,lat,a in [(1000,1.5,10),(1015,5,10),(1030,5.1,700)]]
        r=report(events)
        self.assertEqual(r['metrics']['reliable_distance_miles'],0)
        self.assertEqual(r['metrics']['rejected_jumps'],1)
        self.assertEqual(r['metrics']['approximate_fixes'],1)
        self.assertFalse(r['evidence'])

    def test_receptions_deduplicate_and_require_nearby_fix_time(self):
        event=reception()
        old=dict(event,packet_id=4,rx_time=950)
        r=report([event,event,old])
        self.assertEqual(r['metrics']['received_packets'],2)
        self.assertEqual(r['metrics']['heard_nodes'],1)
        self.assertEqual(len(r['evidence']),1)

    def test_any_rf_counts_as_covered_without_a_traceroute_or_decoding(self):
        event=reception(encrypted=True,rssi=None,snr=None)
        r=report([event,event])
        self.assertEqual(r['trace_count'],0)
        self.assertEqual(r['metrics']['covered_receptions'],1)
        self.assertEqual(r['metrics']['covered_locations'],1)
        self.assertTrue(r['evidence'][0]['covered'])
        self.assertTrue(r['evidence'][0]['encrypted'])
        self.assertEqual(r['evidence'][0]['location_quality'],'precise')

    def test_unknown_and_approximate_locations_do_not_discard_rf_coverage(self):
        event=reception(position=None)
        r=report([event,dict(event,packet_id=4,position=position(900,accuracy=700))])
        self.assertEqual(r['metrics']['covered_receptions'],2)
        self.assertEqual(r['metrics']['unlocated_receptions'],1)
        self.assertEqual(r['metrics']['approximate_covered_receptions'],1)
        self.assertEqual(len(r['evidence']),1)
        self.assertTrue(r['evidence'][0]['covered'])
        self.assertEqual(r['evidence'][0]['location_quality'],'approximate')

    def test_timeout_does_not_erase_received_coverage_or_count_as_covered(self):
        event=reception()
        r=report([event,trace('timeout')])
        self.assertEqual(r['metrics']['covered_locations'],1)
        self.assertTrue(next(p for p in r['evidence'] if p['kind']=='heard')['covered'])
        self.assertFalse(next(p for p in r['evidence'] if p['kind']=='no_reply')['covered'])

    def test_reception_cells_use_receiver_grid_not_sender_or_signal_threshold(self):
        event=reception(encrypted=True,channel=227,channel_kind='hash',rssi=-150,snr=-25)
        r=report([event,event,trace('success')])
        self.assertEqual(r['metrics']['validated_cells'],1)
        cell=r['coverage_cells'][0]
        self.assertEqual(cell['area_id'],'test');self.assertEqual(cell['status'],'RECEIVED')
        self.assertEqual(cell['id'].split(':')[1],'34')
        self.assertEqual(cell['samples'],1);self.assertEqual(cell['senders'],1);self.assertEqual(cell['receivers'],1)
        self.assertEqual(cell['channel_contexts'],[dict(channel=227,channel_kind='hash')])
        self.assertEqual((cell['avg_rssi'],cell['avg_snr']),(-150,-25))
        self.assertEqual(report([trace('success')])['coverage_cells'],[])

    def test_uncertain_and_boundary_crossing_fixes_stay_points_without_validating_cells(self):
        events=[reception(position=position(980)),
                reception(packet_id=4,position=position(1000,accuracy=101)),
                reception(packet_id=5,position=dict(position(),source='radio_position')),
                reception(packet_id=6,position=position(1000,lat=1+34/69))]
        r=report(events)
        self.assertEqual(r['metrics']['received_packets'],4)
        self.assertEqual(r['metrics']['validated_cells'],0)
        self.assertEqual(r['metrics']['boundary_ambiguous_receptions'],1)
        self.assertEqual(len(r['evidence']),4)
        self.assertTrue(r['evidence'][-1]['cell_ambiguous'])
        self.assertEqual(report([reception(position=position(1001))])['metrics']['validated_cells'],1)

    def test_cell_cutoff_and_fresh_observation_do_not_relabel_old_samples(self):
        events=[reception(),reception(packet_id=4,time=1100,rx_time=1100,position=position(1100))]
        result=aggregate_reception_cells(events,AREAS,cutoff=1050)
        self.assertEqual(result['validated_cells'],1)
        self.assertEqual(result['coverage_cells'][0]['samples'],1)
        self.assertEqual(result['stale_cells'][0]['samples'],1)
        self.assertEqual(result['stale_cells'][0]['status'],'STALE')

    def test_fix_age_movement_uncertainty_does_not_paint_a_neighboring_cell(self):
        # This point is about 81 m inside the cell. Reported accuracy is 10 m,
        # but a two-second gap permits another 107 m of plausible driving.
        lat=1+(34+.05)/69
        fresh=reception(position=position(1000,lat=lat))
        aged=reception(position=position(998,lat=lat))
        self.assertEqual(report([fresh])['metrics']['validated_cells'],1)
        aged_report=report([aged])
        self.assertEqual(aged_report['metrics']['validated_cells'],0)
        self.assertEqual(aged_report['metrics']['boundary_ambiguous_receptions'],1)
        self.assertTrue(aged_report['evidence'][0]['cell_ambiguous'])
        self.assertEqual(aged_report['metrics']['received_packets'],1)
        # A nearby later GPS fix carries the same temporal uncertainty.
        self.assertEqual(report([reception(position=position(1002,lat=lat))])['metrics']['validated_cells'],0)

    def test_internet_cache_self_and_zero_start_are_not_direct_reception_proof(self):
        events=[reception(via_mqtt=True),reception(transport=5),reception(source=2),reception(rx_time=1)]
        r=report(events)
        self.assertEqual(r['metrics']['validated_cells'],0);self.assertEqual(r['metrics']['received_packets'],0)
        r=report([reception(hop_start=0,hop_limit=0,encrypted=True),
                  reception(packet_id=4,hop_start=3,hop_limit=3),
                  reception(packet_id=5,hop_start=3,hop_limit=2)])
        self.assertEqual(r['metrics']['direct_receptions'],1)
        self.assertEqual(r['metrics']['relayed_receptions'],1)
        self.assertEqual(r['metrics']['unknown_hops_receptions'],1)

    def test_cell_total_uses_receptions_past_map_point_limit(self):
        events=[reception(packet_id=i+1) for i in range(550)]
        r=report(events)
        self.assertEqual(len(r['evidence']),500)
        self.assertEqual(r['coverage_cells'][0]['samples'],550)
        self.assertEqual(r['metrics']['received_packets'],550)

    def test_legacy_pre_session_reception_remains_visible_without_validating_cells(self):
        event=reception()
        r=summarize([dict(body=json.dumps(event))],1,AREAS,started_at=1001.2)
        self.assertEqual(r['metrics']['received_packets'],1)
        self.assertEqual(r['metrics']['validated_cells'],0)
        self.assertEqual(r['metrics']['pre_session_receptions'],1)
        self.assertEqual(r['evidence'][0]['cell_excluded_reason'],'before_session')
        self.assertEqual(aggregate_reception_cells([dict(event,session_started_at=1001.2)],AREAS)['coverage_cells'],[])

if __name__=='__main__':unittest.main()
