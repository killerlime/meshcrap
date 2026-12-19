package org.meshcrap.survey;
import org.junit.Test;
import static org.junit.Assert.*;
import org.meshtastic.proto.MeshProtos;

public class DiscoveryPolicyTest {
 @Test public void boundaryIsInclusiveAndUnknownFutureStaleAreRejected(){
  long now=2_000_000,window=86400;
  assertTrue(DiscoveryPolicy.recent(now-window,now,window));
  assertTrue(DiscoveryPolicy.recent(now,now,window));
  assertFalse(DiscoveryPolicy.recent(now-window-1,now,window));
  assertFalse(DiscoveryPolicy.recent(0,now,window));
  assertFalse(DiscoveryPolicy.recent(-1,now,window));
  assertFalse(DiscoveryPolicy.recent(now+1,now,window));
 }
 @Test public void cacheReadNeverRenewsDiscoveryAge(){
  long original=1_000_000;
  assertTrue(DiscoveryPolicy.eligible(123,456,false,original,original+86400,86400,false));
  assertFalse(DiscoveryPolicy.eligible(123,456,false,original,original+86401,86400,false));
 }
 @Test public void noGpsOrUserIsNeededForRecentRfDiscovery(){
  var discovered=MeshProtos.NodeInfo.newBuilder().setNum(123).setLastHeard(1000).build();
  assertFalse(discovered.hasPosition());
  assertTrue(DiscoveryPolicy.eligible(Integer.toUnsignedLong(discovered.getNum()),456,discovered.getViaMqtt(),Integer.toUnsignedLong(discovered.getLastHeard()),1100,86400,false));
 }
 @Test public void failuresRepliesManualAndNewAdvertsCannotRepeatInOuting(){
  for(long now:new long[]{1000,1001,1000+8*3600,1000+86400})
   assertFalse(DiscoveryPolicy.eligible(123,456,false,now,now,86400,true));
  // Starting a genuinely new outing creates a new persisted attempt scope.
  assertTrue(DiscoveryPolicy.eligible(123,456,false,1000,1000,86400,false));
 }
 @Test public void mqttBroadcastSelfAndInvalidIdsNeverBecomeTargets(){
  assertFalse(DiscoveryPolicy.eligible(123,456,true,1000,1000,86400,false));
  for(long dest:new long[]{0,0xffffffffL,456})assertFalse(DiscoveryPolicy.eligible(dest,456,false,1000,1000,86400,false));
  assertTrue(DiscoveryPolicy.eligible(0xf1234567L,456,false,1000,1000,86400,false));
 }
 @Test public void timeWindowIsAdjustableButBounded(){
  assertFalse(DiscoveryPolicy.validWindow(299));assertTrue(DiscoveryPolicy.validWindow(300));
  assertTrue(DiscoveryPolicy.validWindow(604800));assertFalse(DiscoveryPolicy.validWindow(604801));
  assertFalse(DiscoveryPolicy.recent(1000,5000,3600));assertTrue(DiscoveryPolicy.recent(1000,5000,86400));
  assertEquals("1 day",DiscoveryPolicy.label(86400));assertEquals("6 hours",DiscoveryPolicy.label(21600));
 }
}
