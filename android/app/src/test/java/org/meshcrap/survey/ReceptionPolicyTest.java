package org.meshcrap.survey;
import org.junit.Test;
import static org.junit.Assert.*;
import org.meshtastic.proto.MeshProtos;
import com.google.protobuf.ByteString;

public class ReceptionPolicyTest {
 @Test public void encryptedAndDecodedBothCountWithoutSignalMeasurements(){
  var encrypted=MeshProtos.MeshPacket.newBuilder().setFrom(123).setId(7).setRxTime(1000).setEncrypted(ByteString.copyFromUtf8("opaque")).build();
  var decoded=encrypted.toBuilder().setDecoded(MeshProtos.Data.getDefaultInstance()).build();
  for(var p:new MeshProtos.MeshPacket[]{encrypted,decoded})assertTrue(ReceptionPolicy.current(Integer.toUnsignedLong(p.getFrom()),456,Integer.toUnsignedLong(p.getId()),Integer.toUnsignedLong(p.getRxTime()),1100,990,p.getViaMqtt(),p.getChannel(),!p.hasDecoded(),p.getTransportMechanismValue()));
 }
 @Test public void bootstrapPausedAndFuturePacketsCannotBecomeFreshEvidence(){
  assertFalse(ReceptionPolicy.current(123,456,7,1000,1100,1001,false,0,false,1));
  assertFalse(ReceptionPolicy.current(123,456,7,1000,1121,990,false,0,false,1));
  assertFalse(ReceptionPolicy.current(123,456,7,0,1100,990,false,0,false,1));
  assertFalse(ReceptionPolicy.current(123,456,7,1101,1100,990,false,0,false,1));
  assertFalse(ReceptionPolicy.current(123,456,7,1000,1100,0,false,0,false,1));
  assertTrue(ReceptionPolicy.current(123,456,7,1000,1120,1000,false,0,false,1));
 }
 @Test public void internetSelfInvalidAndBroadcastSourcesNeverValidateCoverage(){
  assertFalse(ReceptionPolicy.current(123,456,7,1000,1100,990,true,0,false,1));
  for(int transport:new int[]{-1,5,6,7})assertFalse(ReceptionPolicy.current(123,456,7,1000,1100,990,false,0,false,transport));
  for(long source:new long[]{0,456,0xffffffffL})assertFalse(ReceptionPolicy.current(source,456,7,1000,1100,990,false,0,false,1));
  for(long id:new long[]{0,-1,0x100000000L})assertFalse(ReceptionPolicy.current(123,456,id,1000,1100,990,false,0,false,1));
 }
 @Test public void encryptedChannelHashIsNotAConfiguredSlot(){
  for(int channel:new int[]{0,7,8,255})assertTrue(ReceptionPolicy.current(123,456,7,1000,1100,990,false,channel,true,1));
  for(int channel:new int[]{8,255})assertFalse(ReceptionPolicy.current(123,456,7,1000,1100,990,false,channel,false,1));
  assertFalse(ReceptionPolicy.current(123,456,7,1000,1100,990,false,256,true,1));
 }
 @Test public void replayIdentitySurvivesUploadAndReconnectionButKeepsLaterReception(){
  String first=ReceptionPolicy.identity("outing-a",123,7,0,1000);
  assertEquals(first,ReceptionPolicy.identity("outing-a",123,7,0,1000));
  assertNotEquals(first,ReceptionPolicy.identity("outing-a",123,7,0,1001));
  assertNotEquals(first,ReceptionPolicy.identity("outing-b",123,7,0,1000));
  assertNotEquals(first,ReceptionPolicy.identity("outing-a",124,7,0,1000));
  assertNotEquals(first,ReceptionPolicy.identity("outing-a",123,7,1,1000));
 }
 @Test public void fixScoreUsesReceiveTimeAndPrefersPrecisePhoneOverUnknownRadioAccuracy(){
  assertEquals(2,ReceptionPolicy.fixScore(998,1000,1100,true,20));
  assertEquals(2,ReceptionPolicy.fixScore(1002,1000,1100,true,20));
  assertTrue(ReceptionPolicy.fixScore(998,1000,1100,true,20)<ReceptionPolicy.fixScore(1000,1000,1100,false,Double.NaN));
  assertTrue(ReceptionPolicy.fixScore(1016,1000,1100,true,20)>1_000_000);
  assertEquals(Long.MAX_VALUE,ReceptionPolicy.fixScore(1101,1000,1100,true,20));
  assertEquals(Long.MAX_VALUE,ReceptionPolicy.fixScore(0,1000,1100,true,20));
  assertEquals(Long.MAX_VALUE,ReceptionPolicy.fixScore(1000,1000,1000+86401,true,20));
 }
 @Test public void missingSignalsAreUnknownAndZeroSnrRemainsValidWhenMeasured(){
  assertNull(ReceptionPolicy.rssi(0));assertNull(ReceptionPolicy.rssi(-201));
  assertNull(ReceptionPolicy.snr(0,0));assertNull(ReceptionPolicy.snr(Float.NaN,-100));
  assertEquals(Integer.valueOf(-100),ReceptionPolicy.rssi(-100));
  assertEquals(Float.valueOf(0),ReceptionPolicy.snr(0,-100));
  assertEquals(Float.valueOf(-10),ReceptionPolicy.snr(-10,0));
 }
}
