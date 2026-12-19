import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'source/dashboard'))
from packet_details import describe_packet
class Packets(unittest.TestCase):
    def test_relay_byte_never_becomes_a_verified_identity(self):
        nodes=[dict(node_num=0x12345647,long_name='A'),dict(node_num=0x23456747,long_name='B')]
        p=describe_packet({'relayNode':0x47,'id':10,'decoded':{'private':'not returned'}},nodes)
        self.assertEqual(p['relay']['candidate_count'],2);self.assertEqual(p['relay']['certainty'],'tag_only');self.assertEqual(p['packet_id'],'0x0000000A');self.assertNotIn('decoded',p)
    def test_missing_relay_is_unknown_not_direct(self):
        for value in [0,None,-1,256,True,'47']:self.assertIsNone(describe_packet({'relayNode':value})['relay'])
    def test_mqtt_and_receiver_provenance_survive(self):
        p=describe_packet({'viaMqtt':True,'_collectorReceiverId':'!12345678','_collectorObservationType':'BUFFERED'})
        self.assertTrue(p['via_mqtt']);self.assertEqual(p['observation'],'BUFFERED');self.assertEqual(p['receiver'],'!12345678')
if __name__=='__main__':unittest.main()
