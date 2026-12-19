package org.meshcrap.survey;

import android.Manifest;
import android.app.*;
import android.bluetooth.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.location.*;
import android.os.*;
import org.meshtastic.proto.MeshProtos;
import org.meshtastic.proto.Portnums;
import org.json.*;
import java.util.*;
import java.util.concurrent.*;
import java.net.*;
import java.nio.charset.StandardCharsets;

public final class SurveyService extends Service implements MeshBle.Listener {
    static SurveyService instance;
    static final SurveyActivityLog activityLog=new SurveyActivityLog();
    private static void log(String text){activityLog.add(System.currentTimeMillis(),text);}
    static String summary="Disconnected. Pair with the collector, then connect a radio.";
    final Map<Integer,String> channels=new HashMap<>();
    private boolean receptionRecords=false;
    private long flowReceived=0,flowAccepted=0,recordingSince=0,receivedCount=0;
    private final Set<Long> heardNodes=new HashSet<>();
    private final ArrayDeque<JSONObject> locationHistory=new ArrayDeque<>();
    private String localOuting="";private long localStarted=0;
    private String offlinePermit="";private long offlineIssued=0,offlineUntil=0;private int offlineSource=0,syncFailures=0;
    private final Handler h=new Handler(Looper.getMainLooper());
    private final ExecutorService network=Executors.newSingleThreadExecutor();
    private final Map<Integer,MeshProtos.NodeInfo> nodes=new HashMap<>();
    private MeshBle ble;private Outbox outbox;private LocationManager locations;private Location phoneLocation;
    private boolean ready=false,armed=false,disposed=false,syncing=false,radioFailure=false;
    private boolean collectorResponding=false,phoneControls=false,uploadRejected=false;
    private final SurveyControlState controlState=new SurveyControlState();
    private int own=0,channel=0,nonce;private long survey=0,leaseUntil=0,lastSync=0,lastLocation=0,lastHeartbeat=0,connectedAt=0;
    private String nodePrefix="my";
    private String area="",message="Connecting…",endpoint,token;
    private String startupFailure="",lastNotificationState="";
    private volatile HttpURLConnection connection;
    private long clock(){return SystemClock.elapsedRealtime();}
    private String receptionScope(){return "heard_"+own+"_"+(localOuting.isEmpty()?Long.toString(survey):localOuting);}
    private static long epoch(){return System.currentTimeMillis()/1000;}
    private static long unsigned(int n){return Integer.toUnsignedLong(n);}
    private static String id(int n){return String.format(Locale.ROOT,"!%08x",n);}
    private String name(int n){MeshProtos.NodeInfo info=nodes.get(n);return info!=null&&!info.getUser().getLongName().isEmpty()?info.getUser().getLongName():id(n);}
    private boolean offlineAllowed(){if(!localOuting.isEmpty())return own!=0&&own==offlineSource&&epoch()>=localStarted;return OfflineRules.valid(survey,offlineSource,own,offlineIssued,offlineUntil,epoch(),offlinePermit);}
    private boolean authorized(){return !uploadRejected&&(clock()<leaseUntil||offlineAllowed());}
    private String lastSavedOffline="";
    private void rememberOffline()throws Exception {
        String value=new JSONObject().put("endpoint",endpoint).put("token",token).put("survey",survey).put("source",own)
            .put("rejected",uploadRejected).put("outing",localOuting).put("started",localStarted).put("issued",offlineIssued).put("until",offlineUntil).put("permit",offlinePermit).put("area",area).toString();
        if(!value.equals(lastSavedOffline)){PrivateStore.save(this,"offline",value);lastSavedOffline=value;}
    }
    private void restoreOffline(){try{
        String saved=PrivateStore.read(this,"offline");if(saved.isEmpty())return;JSONObject state=new JSONObject(saved);
        if(!endpoint.equals(state.optString("endpoint"))||!token.equals(state.optString("token")))return;
        uploadRejected=state.optBoolean("rejected",false);
        if(!state.optString("outing").isEmpty()&&state.optInt("source")==own&&state.optLong("started")>0&&epoch()>=state.optLong("started")){
            localOuting=UUID.fromString(state.getString("outing")).toString();localStarted=state.getLong("started");survey=1;offlineSource=own;area="Phone outing";receptionRecords=true;
            message="Restored phone outing. Resume recording when ready.";return;
        }
        if(!OfflineRules.valid(state.optLong("survey"),state.optInt("source"),own,state.optLong("issued"),state.optLong("until"),epoch(),state.optString("permit")))return;
        survey=state.getLong("survey");offlineSource=own;offlineIssued=state.getLong("issued");offlineUntil=state.getLong("until");offlinePermit=state.getString("permit");area=state.optString("area");receptionRecords=true;
        message="Restored outing. Resume recording when ready. Saved records upload when connected.";
    }catch(Exception e){message="Saved outing could not be restored. Connect to the collector to confirm it.";}}
    private JSONObject outing(){try{return localOuting.isEmpty()?null:new JSONObject().put("id",localOuting).put("started_at",localStarted);}catch(Exception e){throw new IllegalStateException(e);}}
    private void localControl(boolean start){
        pause(start?"Starting phone outing":"Ending phone outing");
        try{
            if(start){localOuting=UUID.randomUUID().toString();localStarted=epoch();offlineSource=own;survey=1;area="Phone outing";offlinePermit="";receptionRecords=true;receivedCount=0;heardNodes.clear();rememberOffline();}
            if(!outbox.add(new JSONObject().put("id",UUID.randomUUID().toString()).put("kind",start?"outing_start":"outing_end").put("outing",outing()).put("source",unsigned(own)).put("time",epoch())))throw new java.io.IOException("Storage full");
            if(start){message=arm();log("Phone outing started. Recording does not require a collector connection.");}
            else{localOuting="";localStarted=0;survey=0;offlineUntil=0;leaseUntil=0;rememberOffline();message="Outing ended on phone. Saved records will upload automatically when connected.";log(message);}
            lastSync=0;notifyState();
        }catch(Exception e){pause("Could not save the outing change. Records retained; check phone storage before continuing.");}
    }
    private boolean isLocal(){MeshProtos.NodeInfo info=nodes.get(own);return info!=null&&(info.getUser().getShortName().trim().toLowerCase(Locale.ROOT).startsWith(nodePrefix)||info.getUser().getLongName().trim().toLowerCase(Locale.ROOT).startsWith(nodePrefix+" "));}
    public IBinder onBind(Intent i){return null;}
    public void onCreate(){super.onCreate();instance=this;outbox=new Outbox(this);
        NotificationManager manager=getSystemService(NotificationManager.class);manager.createNotificationChannel(new NotificationChannel("survey","Survey connection",NotificationManager.IMPORTANCE_LOW));
    }
    @android.annotation.SuppressLint("MissingPermission") public int onStartCommand(Intent intent,int flags,int startId){
        if(intent==null){stopSelf();return START_NOT_STICKY;}
        if("pause".equals(intent.getAction())){pause("Paused from notification");return START_NOT_STICKY;}
        if("stop".equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
        if(ble!=null)return START_NOT_STICKY;
        try{
            if(Build.VERSION.SDK_INT>=29){
                int types=android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE;
                if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED)types|=android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION;
                startForeground(1,notification(),types);
            }else startForeground(1,notification());
            JSONObject setup=new JSONObject(PrivateStore.read(this));endpoint=setup.getString("url");token=setup.getString("token");nodePrefix=setup.getString("node_prefix").trim().toLowerCase(Locale.ROOT);if(!nodePrefix.matches("[a-z][a-z0-9]{0,7}"))throw new IllegalArgumentException("Invalid node prefix");
            BluetoothAdapter adapter=getSystemService(BluetoothManager.class).getAdapter();
            if(adapter==null||!adapter.isEnabled())throw new IllegalStateException("Turn Bluetooth on first");
            nonce=new java.security.SecureRandom().nextInt();if(nonce==0)nonce=1;
            log("Connecting to the selected radio. Saved pairing loaded.");connectedAt=clock();ble=new MeshBle(this,adapter.getRemoteDevice(intent.getStringExtra("mac")),h,this);
            locations=getSystemService(LocationManager.class);
            if(checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)==PackageManager.PERMISSION_GRANTED){
                Location cached=locations.getLastKnownLocation(LocationManager.GPS_PROVIDER);if(cached!=null)locationListener.onLocationChanged(cached);
                if(locations.isProviderEnabled(LocationManager.GPS_PROVIDER))locations.requestLocationUpdates(LocationManager.GPS_PROVIDER,2000,0,locationListener);
            }
            h.post(tick);
        }catch(Exception e){startupFailure="Could not start the connection. Check Bluetooth, app permissions and saved pairing, then reopen the app.";message=startupFailure;summary=message;log(message);stopSelf();}
        return START_NOT_STICKY;
    }
    private Notification notification(){
        PendingIntent open=PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent pause=PendingIntent.getService(this,1,new Intent(this,SurveyService.class).setAction("pause"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent stop=PendingIntent.getService(this,2,new Intent(this,SurveyService.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        int state=notificationState();
        String status=state==0?"Good":state==1?"Connecting":collectorResponding?"Needs attention":"Offline";
        String detail=uploadRejected?"Upload rejected; saved data retained":!ready?"Waiting for radio connection":!collectorResponding?"Saving on phone; upload retries automatically":armed?"Listening for RF packets":"Connected; recording paused";
        return new Notification.Builder(this,"survey").setSmallIcon(state==0?R.drawable.status_good:state==1?R.drawable.status_connecting:R.drawable.status_attention)
            .setColor(state==0?0xff238636:state==1?0xffffc107:0xffd32f2f).setColorized(true).setOnlyAlertOnce(true)
            .setContentTitle("Meshcrap Survey · "+status).setContentText(detail+" · "+outbox.count()+" queued")
            .setStyle(new Notification.BigTextStyle().bigText(detail+"\n"+(own==0?"Connecting to selected radio":name(own)+" · "+id(own))+"\n"+outbox.count()+" records saved for upload"))
            .setContentIntent(open).setOngoing(true)
            .addAction(new Notification.Action.Builder(null,"Pause",pause).build()).addAction(new Notification.Action.Builder(null,"Stop",stop).build()).build();
    }
    private int notificationState(){
        if(uploadRejected||radioFailure||outbox.count()>=Outbox.LIMIT-100||syncFailures>0||(!ready&&connectedAt>0&&clock()-connectedAt>120000))return 2;
        if(!ready||!collectorResponding)return 1;
        if(survey>0&&(!authorized()||(armed&&position()==null)))return 2;
        return 0;
    }
    private void notifyState(){getSystemService(NotificationManager.class).notify(1,notification());}
    void pause(String reason){controlState.pause();armed=false;if(!reason.equals(message))log(reason);message=reason;notifyState();}
    String arm(){
        if(controlState.blocksRequests())return "Waiting for collector confirmation of the survey change.";
        if(!ready||!isLocal()||survey==0||!authorized())return "Connect a local radio and start an outing. The collector may be offline.";
        if(!receptionRecords)return "Update the collector to support passive receptions before recording.";
        recordingSince=epoch();armed=true;
        heardNodes.clear();heardNodes.addAll(outbox.receptionSenders(receptionScope()));receivedCount=outbox.receptionCount(receptionScope());
        outbox.pruneReceptions(receptionScope(),epoch()-86400);
        message=position()==null?"Listening. Heard packets will be saved; a GPS fix is needed to place them on the map.":"Listening for RF packets. No traceroutes are sent.";
        log(message);notifyState();return message;
    }
    public void written(byte[] raw){} // Local configuration/heartbeats only; no RF packets are submitted.
    public void ready(){radioFailure=false;log("Bluetooth connected. Reading radio configuration.");ble.send(MeshProtos.ToRadio.newBuilder().setWantConfigId(nonce).build().toByteArray());message="Reading node and channel configuration…";}
    public void failed(String reason){radioFailure=true;ready=false;pause(reason);}
    public void received(byte[] raw){try{
        MeshProtos.FromRadio from=MeshProtos.FromRadio.parseFrom(raw);
        if(from.hasMyInfo()){
            int number=from.getMyInfo().getMyNodeNum();if(own!=0&&number!=own){ready=false;pause("Source radio changed. Stop and reconnect to verify it.");return;}if(own==0){channel=getSharedPreferences("survey-settings",0).getInt("channel_"+number,0);own=number;restoreOffline();}own=number;
        }
        if(from.hasNodeInfo()){nodes.put(from.getNodeInfo().getNum(),from.getNodeInfo());rememberRadioPosition(from.getNodeInfo());}
        if(from.hasChannel()){
            var c=from.getChannel();
            if(ready){pause("Channel configuration changed. Resume recording after checking the radio.");}
            if(c.getRoleValue()!=0){String n=c.getSettings().getName();channels.put(c.getIndex(),n.isEmpty()?"Unnamed "+c.getRole().name():n);}else channels.remove(c.getIndex());
        }
        if(from.getConfigCompleteId()==nonce){ready=SurveyRules.validId(unsigned(own))&&isLocal()&&!channels.isEmpty();message=ready?"Connected. Confirm the displayed local node, then tap Start survey here.":"This radio is not identified as a local node, or its configuration is incomplete.";log(message);notifyState();}
        if(from.getRebooted()){ready=false;pause("Radio restarted. Stop and reconnect.");}
        if(from.hasPacket())packet(from.getPacket());
    }catch(Exception e){pause("Could not decode a radio message; reconnect before continuing.");ready=false;}}
    private void packet(MeshProtos.MeshPacket p)throws Exception {
        if(p.getViaMqtt()||p.getTransportMechanismValue()>4)return;
        int n=p.getFrom();long now=epoch(),rx=unsigned(p.getRxTime());
        // Only live RF receptions while recording count; cached node lists never create evidence.
        if(receptionRecords&&survey>0&&ready&&armed&&authorized()&&ReceptionPolicy.current(unsigned(n),unsigned(own),unsigned(p.getId()),rx,now,recordingSince,p.getViaMqtt(),p.getChannel(),!p.hasDecoded(),p.getTransportMechanismValue())){
            String key=ReceptionPolicy.identity(receptionScope(),unsigned(n),unsigned(p.getId()),p.getChannel(),rx);
            JSONObject e=new JSONObject().put("id",key).put("kind","reception").put("outing",outing()).put("offline_permit",offlinePermit.isEmpty()?null:offlinePermit).put("survey_id",survey).put("source",unsigned(own)).put("time",now)
                .put("sender",unsigned(n)).put("packet_id",unsigned(p.getId())).put("channel",p.getChannel()).put("channel_kind",p.hasDecoded()?"slot":"hash").put("rx_time",rx)
                .put("rssi",ReceptionPolicy.rssi(p.getRxRssi())==null?JSONObject.NULL:ReceptionPolicy.rssi(p.getRxRssi())).put("snr",ReceptionPolicy.snr(p.getRxSnr(),p.getRxRssi())==null?JSONObject.NULL:ReceptionPolicy.snr(p.getRxSnr(),p.getRxRssi()))
                .put("via_mqtt",false).put("encrypted",!p.hasDecoded()).put("transport",p.getTransportMechanismValue());
            if(p.getHopStart()<=7&&p.getHopLimit()<=7){
                e.put("hop_start",p.getHopStart()).put("hop_limit",p.getHopLimit());
                if(p.hasDecoded()&&p.getDecoded().hasBitfield())e.put("hop_start_known",true);
                if(p.getHopStart()>=p.getHopLimit()&&(p.getHopStart()>0||(p.hasDecoded()&&p.getDecoded().hasBitfield())))e.put("hops_used",p.getHopStart()-p.getHopLimit());
            }
            if(p.getRelayNode()>0&&p.getRelayNode()<=255)e.put("relay_node",p.getRelayNode());
            JSONObject loc=positionAt(rx);if(loc!=null)e.put("position",loc);
            int saved=outbox.addReception(e,receptionScope(),unsigned(n),rx);
            if(saved>0){flowReceived=clock();receivedCount++;heardNodes.add(unsigned(n));if(receivedCount==1||receivedCount%25==0)log("Saved "+receivedCount+" RF receptions from "+heardNodes.size()+" nodes this outing.");}
            else if(saved<0)pause("Phone storage is full. Upload saved records before continuing.");
        }
        if(n==own){
            if(p.hasDecoded()&&p.getDecoded().getPortnum()==Portnums.PortNum.POSITION_APP)try{
                MeshProtos.NodeInfo prior=nodes.get(own);if(prior!=null){var updated=prior.toBuilder().setPosition(MeshProtos.Position.parseFrom(p.getDecoded().getPayload())).build();nodes.put(own,updated);rememberRadioPosition(updated);}
            }catch(com.google.protobuf.InvalidProtocolBufferException ignored){}return;
        }
        if(!SurveyRules.validId(unsigned(n)))return;
        MeshProtos.NodeInfo.Builder node=nodes.containsKey(n)?nodes.get(n).toBuilder():MeshProtos.NodeInfo.newBuilder().setNum(n);
        if(rx>0&&rx<=now)node.setLastHeard((int)Math.max(unsigned(node.getLastHeard()),rx)).setViaMqtt(false);
        if(p.hasDecoded()){
            try{
                var data=p.getDecoded();
                if(data.getPortnum()==Portnums.PortNum.POSITION_APP)node.setPosition(MeshProtos.Position.parseFrom(data.getPayload()));
                if(data.getPortnum()==Portnums.PortNum.NODEINFO_APP)node.setUser(MeshProtos.User.parseFrom(data.getPayload()));
            }catch(com.google.protobuf.InvalidProtocolBufferException ignored){} // The envelope remains valid even with malformed optional content.
        }
        nodes.put(n,node.build());
    }
    private final LocationListener locationListener=new LocationListener(){public void onLocationChanged(Location location){
        if(!(Build.VERSION.SDK_INT>=31?location.isMock():location.isFromMockProvider())){phoneLocation=location;JSONObject fix=phonePosition();if(fix!=null)rememberPosition(fix);}
    }};
    private JSONObject phonePosition(){try{
        if(phoneLocation!=null&&phoneLocation.hasAccuracy()&&SurveyRules.travellingAccuracyValid(phoneLocation.getAccuracy())&&SystemClock.elapsedRealtimeNanos()>=phoneLocation.getElapsedRealtimeNanos()&&SystemClock.elapsedRealtimeNanos()-phoneLocation.getElapsedRealtimeNanos()<=SurveyRules.POSITION_MAX_AGE_SECONDS*1_000_000_000L&&SurveyRules.travellingPositionFresh(phoneLocation.getTime()/1000,epoch())&&SurveyRules.validPosition(phoneLocation.getLatitude(),phoneLocation.getLongitude()))
            return new JSONObject().put("lat",phoneLocation.getLatitude()).put("lon",phoneLocation.getLongitude()).put("time",phoneLocation.getTime()/1000).put("source","phone_gps").put("accuracy_m",phoneLocation.getAccuracy());
    }catch(Exception ignored){}return null;}
    private JSONObject radioPosition(MeshProtos.NodeInfo node){try{
        if(node!=null&&node.getNum()==own&&node.hasPosition()){
            var p=node.getPosition();double lat=p.getLatitudeI()*1e-7,lon=p.getLongitudeI()*1e-7;
            if(p.getLocationSource()==MeshProtos.Position.LocSource.LOC_INTERNAL&&SurveyRules.validPosition(lat,lon)&&SurveyRules.travellingPositionFresh(positionTime(p),epoch()))return new JSONObject().put("lat",lat).put("lon",lon).put("time",positionTime(p)).put("source","radio_position");
        }
    }catch(Exception ignored){}return null;}
    private JSONObject position(){JSONObject phone=phonePosition();return phone!=null?phone:radioPosition(nodes.get(own));}
    private void rememberRadioPosition(MeshProtos.NodeInfo node){JSONObject fix=radioPosition(node);if(fix!=null)rememberPosition(fix);}
    private void rememberPosition(JSONObject fix){locationHistory.addLast(fix);while(locationHistory.size()>240)locationHistory.removeFirst();}
    private JSONObject positionAt(long rx){
        JSONObject best=null;long distance=Long.MAX_VALUE;
        for(JSONObject fix:locationHistory){long delta=ReceptionPolicy.fixScore(fix.optLong("time"),rx,epoch(),"phone_gps".equals(fix.optString("source")),fix.optDouble("accuracy_m",Double.NaN));if(delta!=Long.MAX_VALUE&&(delta<distance||(delta==distance&&"phone_gps".equals(fix.optString("source"))))){best=fix;distance=delta;}}
        JSONObject current=position();if(current!=null){long delta=ReceptionPolicy.fixScore(current.optLong("time"),rx,epoch(),"phone_gps".equals(current.optString("source")),current.optDouble("accuracy_m",Double.NaN));if(delta!=Long.MAX_VALUE&&(delta<distance||(delta==distance&&"phone_gps".equals(current.optString("source")))))best=current;}
        return best;
    }
    private static long positionTime(MeshProtos.Position p){return unsigned(p.getTimestamp()!=0?p.getTimestamp():p.getTime());}
    String uiCandidateSummary(){return "Heard this outing · "+heardNodes.size()+" nodes · "+receivedCount+" RF receptions";}
    private final Runnable tick=new Runnable(){public void run(){if(disposed)return;
        long now=clock();
        if(!ready&&connectedAt>0&&now-connectedAt>120000&&ble!=null){ble.close();connectedAt=0;pause("Radio configuration did not finish. Stop and reconnect.");}
        if(armed&&!authorized())pause("Offline authorization expired. Saved results are safe; reconnect to the collector to resume.");
        if(ready&&now-lastHeartbeat>=60000){lastHeartbeat=now;try{ble.send(MeshProtos.ToRadio.newBuilder().setHeartbeat(MeshProtos.Heartbeat.newBuilder().setNonce(1)).build().toByteArray());}catch(Exception e){failed("Bluetooth heartbeat could not be sent");}}
        if(armed&&survey>0&&ready&&authorized()&&now-lastLocation>=15000){lastLocation=now;JSONObject loc=position();if(loc!=null)try{
            if(!outbox.add(new JSONObject().put("id",UUID.randomUUID().toString()).put("kind","position").put("outing",outing()).put("offline_permit",offlinePermit.isEmpty()?null:offlinePermit).put("survey_id",survey).put("source",unsigned(own)).put("time",epoch()).put("position",loc)))pause("Location storage is full. Upload saved results before continuing.");
            else log("Saved travelling position for survey #"+survey+"; awaiting collector acknowledgment.");
        }catch(Exception e){pause("Could not save survey location");}}
        if(!syncing&&!controlState.busy()&&now-lastSync>=(syncFailures==0&&outbox.count()>10?2500:OfflineRules.retryDelay(syncFailures))){lastSync=now;sync();}
        summary=(ready?"Connected: ":"Radio: ")+name(own)+" "+(own==0?"":id(own))+"\nChannel "+channel+" · "+channels.getOrDefault(channel,"waiting for configuration")+
            "\n"+(survey>0?"Survey "+survey+" · "+area:"No active website survey")+"\nCollector: "+(now<leaseUntil?"connected":"offline / not yet paired")+
            "\n"+uiCandidateSummary()+"\n"+(armed?"Recording RF receptions":"Recording paused")+
            "\n"+(position()==null?"Waiting for a recent location":"Location available")+"\nSaved for upload: "+outbox.count()+"\n\n"+message;
        String notificationState=notificationState()+":"+armed+":"+ready+":"+outbox.count()/10;
        if(!notificationState.equals(lastNotificationState)){lastNotificationState=notificationState;notifyState();}
        h.postDelayed(this,1000);
    }};
    private static final class CollectorFailure extends java.io.IOException {final int code;CollectorFailure(int code){super("Collector HTTP "+code);this.code=code;}}
    private void sync(){syncing=true;final long syncStarted=clock();
        try{
            JSONArray events=outbox.batch();JSONObject request=new JSONObject().put("source",unsigned(own)).put("name",name(own)).put("ready",ready).put("armed",armed).put("channel",channel).put("nearby",heardNodes.size()).put("events",events);
            network.execute(()->{try{
                URL url=new URL(endpoint);HttpURLConnection conn=(HttpURLConnection)url.openConnection();connection=conn;
                conn.setInstanceFollowRedirects(false);conn.setConnectTimeout(10000);conn.setReadTimeout(12000);conn.setRequestMethod("POST");conn.setRequestProperty("Content-Type","application/json");conn.setRequestProperty("Authorization","Bearer "+token);conn.setDoOutput(true);
                byte[] body=request.toString().getBytes(StandardCharsets.UTF_8);conn.setFixedLengthStreamingMode(body.length);
                try(var output=conn.getOutputStream()){output.write(body);}
                int response=conn.getResponseCode();if(response!=200)throw new CollectorFailure(response);
                byte[] bytes;try(var input=conn.getInputStream();var output=new java.io.ByteArrayOutputStream()){
                    byte[] buffer=new byte[4096];int count;
                    while((count=input.read(buffer))!=-1){if(output.size()+count>65536)throw new java.io.IOException("Response too large");output.write(buffer,0,count);}bytes=output.toByteArray();
                }
                JSONObject reply=new JSONObject(new String(bytes,StandardCharsets.UTF_8));
                h.post(()->{if(disposed)return;try{
                    outbox.acknowledge(reply.getJSONArray("accepted"),events);if(reply.getJSONArray("accepted").length()>0)flowAccepted=clock();if(reply.getJSONArray("accepted").length()>0)log("Collector acknowledged "+reply.getJSONArray("accepted").length()+" saved records; "+outbox.count()+" remain queued.");else if(!collectorResponding)log("Collector connection verified. Saved pairing accepted.");long next=!localOuting.isEmpty()?survey:reply.optBoolean("local_outings",false)?0:reply.optLong("survey_id",0);
                    if(next!=survey){survey=next;receivedCount=0;heardNodes.clear();
                        armed=false;message=next>0?"Survey ready. Resume recording when ready.":"Website survey ended; recording stopped.";notifyState();}
                    uploadRejected=false;syncFailures=0;receptionRecords=reply.optBoolean("reception_records",false);collectorResponding=true;phoneControls=reply.optBoolean("phone_controls",false);if(localOuting.isEmpty())area=reply.optString("area_name","");leaseUntil=syncStarted+Math.min(SurveyRules.LEASE_MS,Math.max(0,reply.optLong("lease_seconds",0))*1000);
                    if(localOuting.isEmpty()){offlinePermit=reply.optString("offline_permit","");offlineUntil=reply.optLong("offline_until",0);offlineIssued=offlineUntil-86400;offlineSource=own;}
                    rememberOffline();
                    if(controlState.synced(survey))message=arm();
                }catch(Exception e){controlState.failed();collectorResponding=false;leaseUntil=0;offlineUntil=0;uploadRejected=true;try{rememberOffline();}catch(Exception ignored){}pause("Collector response was invalid");}finally{syncing=false;}});
            }catch(Exception e){h.post(()->{if(!disposed){syncing=false;collectorResponding=false;leaseUntil=0;syncFailures=Math.min(10,syncFailures+1);
                if(e instanceof CollectorFailure&&((CollectorFailure)e).code<500&&((CollectorFailure)e).code!=429){
                    uploadRejected=true;offlineUntil=0;try{rememberOffline();}catch(Exception ignored){}pause("Collector rejected the upload (HTTP "+((CollectorFailure)e).code+"). Saved records retained; check pairing or collector diagnostics.");
                }else if(!authorized())pause("Collector unavailable. Saved results retained; reconnect to authorize this outing.");
                else if(syncFailures==1)log("Collector offline. Survey continues; saved records will upload automatically.");}});}finally{if(connection!=null)connection.disconnect();connection=null;}});
        }catch(Exception e){syncing=false;leaseUntil=0;pause("Unable to prepare saved results for upload");}
    }
    boolean uiCanStartSession(){return !uploadRejected&&ready&&isLocal()&&survey==0&&!controlState.blocksRequests();}
    boolean uiCanEndSession(){return survey>0&&(!localOuting.isEmpty()||(phoneControls&&collectorResponding&&!controlState.blocksRequests()&&!syncing));}
    void controlSurvey(boolean start){
        if(start?!uiCanStartSession():!uiCanEndSession()){message="Wait for a live collector connection, then try again.";return;}
        if(start||!localOuting.isEmpty()){localControl(start);return;}
        pause(start?"Starting roaming survey…":"Ending survey…");final long commandRevision=controlState.begin();
        try{
            JSONObject command=new JSONObject().put("id",UUID.randomUUID().toString()).put("action",start?"start":"stop").put("survey_id",survey);
            network.execute(()->{HttpURLConnection conn=null;try{
                conn=(HttpURLConnection)new URL(endpoint.substring(0,endpoint.length()-4)+"control").openConnection();connection=conn;
                conn.setInstanceFollowRedirects(false);conn.setConnectTimeout(10000);conn.setReadTimeout(12000);conn.setRequestMethod("POST");conn.setRequestProperty("Content-Type","application/json");conn.setRequestProperty("Authorization","Bearer "+token);conn.setDoOutput(true);
                byte[] body=command.toString().getBytes(StandardCharsets.UTF_8);conn.setFixedLengthStreamingMode(body.length);
                try(var output=conn.getOutputStream()){output.write(body);}
                if(conn.getResponseCode()!=200)throw new java.io.IOException("Collector did not confirm the action (HTTP "+conn.getResponseCode()+"). Refreshing survey status; pairing and saved results are retained.");
                byte[] bytes;try(var input=conn.getInputStream();var output=new java.io.ByteArrayOutputStream()){
                    byte[] buffer=new byte[4096];int count;while((count=input.read(buffer))!=-1){if(output.size()+count>65536)throw new java.io.IOException("Collector response too large");output.write(buffer,0,count);}bytes=output.toByteArray();
                }
                JSONObject reply=new JSONObject(new String(bytes,StandardCharsets.UTF_8));long confirmed=reply.getLong("survey_id");
                if(!reply.optBoolean("ok")||confirmed<=0||!(start?"start":"stop").equals(reply.optString("action")))throw new java.io.IOException("Collector response was invalid");
                h.post(()->{if(disposed)return;controlState.complete(commandRevision,start,confirmed);log(start?"Collector confirmed roaming survey #"+confirmed+" started.":"Collector confirmed survey #"+confirmed+" ended.");lastSync=0;message=start?"Survey started. Checking readiness…":"Survey ended. Saved results will continue uploading.";});
            }catch(Exception e){h.post(()->{if(disposed)return;controlState.failed();lastSync=0;message="Could not confirm survey change. Check Tailscale and collector status before trying again. No command was automatically retried.";log(message);});}finally{if(conn!=null)conn.disconnect();connection=null;}});
        }catch(Exception e){controlState.failed();message="Could not prepare survey action. Try again.";}
    }
    void renderFlow(DataFlowView view){view.update(ready,collectorResponding,syncing&&outbox.count()>0,outbox.count(),flowReceived,0,flowAccepted);}
    // Presentation-only state. These reads never send radio requests.
    boolean uiArmed(){return armed;}
    boolean uiCanPause(){return armed||controlState.blocksRequests();}
    boolean uiCanArm(){return !controlState.blocksRequests()&&!armed&&ready&&isLocal()&&survey>0&&authorized();}
    private String locationLabel(){JSONObject p=position();if(p==null)return "Waiting for GPS · packets still saved, currently unplaced";long age=Math.max(0,epoch()-p.optLong("time"));return ("phone_gps".equals(p.optString("source"))?"Phone GPS ±"+Math.round(p.optDouble("accuracy_m"))+" m":"Radio internal GPS · accuracy unknown")+" · "+(age>=60?(age/60)+" min old":age+"s old")+(age>15||p.optDouble("accuracy_m",101)>100?" · approximate location":"");}
    String[] uiDetails(){
        String next=controlState.blocksRequests()?"Waiting for the collector to confirm survey status. Recording is paused.":!ready?"Next: wait for the radio configuration. If it stalls, disconnect and try again.":uploadRejected?"Upload needs attention. Saved data is retained; check collector pairing or update the collector.":survey==0?"Next: tap Start survey. Network access is optional.":!armed?"Ready: resume recording when you are ready.":position()==null?"Listening. Allow GPS to place received packets on the map.":"Listening for RF packets. No traceroutes are sent.";
        return new String[]{"Radio · "+(own==0?"Connecting…":name(own)+" · "+id(own))+(ready?" · Connected":""),
            "Collector · "+(collectorResponding?"Connected":offlineAllowed()?"Offline · recording on phone; automatic upload when available":"Waiting for connection"),
            "Survey · "+(survey==0?"Not started":area+(!localOuting.isEmpty()?" · saved on phone":" · #"+survey)),
            "Location · "+locationLabel(),
            "Recording · "+(armed?"Listening for RF packets":"Paused"),
            outbox.count()+" records waiting to upload",
            message,next,"Radio channels · "+channels.size()+" configured · all received channels recorded"};
    }
    public void onDestroy(){disposed=true;armed=false;ready=false;
        if(ble!=null)ble.close();if(locations!=null)try{locations.removeUpdates(locationListener);}catch(SecurityException ignored){}h.removeCallbacksAndMessages(null);if(connection!=null)connection.disconnect();network.shutdownNow();
        summary=(startupFailure.isEmpty()?"Stopped. Bluetooth released. ":startupFailure+" ")+outbox.count()+" saved records will upload when you reconnect.";log(summary);outbox.close();instance=null;stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
    }
}
