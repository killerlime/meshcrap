package org.meshcrap.survey;

import android.content.Context;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.sqlite.SQLiteOpenHelper;
import android.database.sqlite.SQLiteDatabase;
import org.json.JSONArray;
import org.json.JSONObject;

final class Outbox extends SQLiteOpenHelper {
    static final int LIMIT=100000;
    private int cachedCount=-1;
    Outbox(Context c){super(c,"survey-outbox.db",null,3);}
    private static void claims(SQLiteDatabase db){db.execSQL("CREATE TABLE IF NOT EXISTS trace_attempts(scope TEXT NOT NULL,destination INTEGER NOT NULL,PRIMARY KEY(scope,destination))");}
    private static void receptions(SQLiteDatabase db){
        db.execSQL("CREATE TABLE IF NOT EXISTS reception_claims(id TEXT PRIMARY KEY,scope TEXT NOT NULL,sender INTEGER NOT NULL,received INTEGER NOT NULL)");
        db.execSQL("CREATE INDEX IF NOT EXISTS reception_scope ON reception_claims(scope)");
    }
    public void onCreate(SQLiteDatabase db){db.execSQL("CREATE TABLE outbox(id TEXT PRIMARY KEY,body TEXT NOT NULL)");claims(db);receptions(db);}
    public void onUpgrade(SQLiteDatabase d,int a,int b){if(a<2){
        claims(d);
        // Recover legacy request intent too, including a crash before the old preferences commit.
        try(Cursor c=d.rawQuery("SELECT body FROM outbox",null)){
            while(c.moveToNext())try{
                JSONObject event=new JSONObject(c.getString(0));
                if(!"trace".equals(event.optString("kind"))||!"requested".equals(event.optString("status")))continue;
                int source=(int)event.getLong("source"),destination=(int)event.getLong("destination");
                JSONObject outing=event.optJSONObject("outing");
                String scope="tried_"+source+"_"+(outing==null?Long.toString(event.getLong("survey_id")):outing.getString("id"));
                ContentValues v=new ContentValues();v.put("scope",scope);v.put("destination",destination);
                d.insertWithOnConflict("trace_attempts",null,v,SQLiteDatabase.CONFLICT_IGNORE);
            }catch(org.json.JSONException e){throw new IllegalStateException("Cannot safely migrate saved request intent",e);}
        }
    }if(a<3){
        receptions(d);
        // Retain pending legacy observations; do not resubmit their RF envelopes after upgrading.
        try(Cursor c=d.rawQuery("SELECT body FROM outbox",null)){
            while(c.moveToNext())try{
                JSONObject e=new JSONObject(c.getString(0));if(!"reception".equals(e.optString("kind")))continue;
                JSONObject outing=e.optJSONObject("outing");
                String scope="heard_"+(int)e.getLong("source")+"_"+(outing==null?Long.toString(e.getLong("survey_id")):outing.getString("id"));
                ContentValues v=new ContentValues();v.put("id",ReceptionPolicy.identity(scope,e.getLong("sender"),e.getLong("packet_id"),e.getInt("channel"),e.getLong("rx_time")));
                v.put("scope",scope);v.put("sender",e.getLong("sender"));v.put("received",e.getLong("rx_time"));d.insertWithOnConflict("reception_claims",null,v,SQLiteDatabase.CONFLICT_IGNORE);
            }catch(org.json.JSONException e){throw new IllegalStateException("Cannot safely migrate saved receptions",e);}
        }
    }}
    synchronized int addReception(JSONObject object,String scope,long sender,long received){
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();
        try{
            // Check the durable claim before capacity: duplicate delivery is not a storage failure.
            try(Cursor c=db.rawQuery("SELECT 1 FROM reception_claims WHERE id=?",new String[]{object.optString("id")})){if(c.moveToFirst())return 0;}
            if(count()>=LIMIT-100)return -1;
            ContentValues claim=new ContentValues();claim.put("id",object.optString("id"));claim.put("scope",scope);claim.put("sender",sender);claim.put("received",received);
            db.insertOrThrow("reception_claims",null,claim);
            ContentValues event=new ContentValues();event.put("id",object.optString("id"));event.put("body",object.toString());db.insertOrThrow("outbox",null,event);
            db.setTransactionSuccessful();return 1;
        }finally{db.endTransaction();cachedCount=-1;}
    }
    synchronized java.util.Set<Long> receptionSenders(String scope){
        java.util.Set<Long> result=new java.util.HashSet<>();
        try(Cursor c=getReadableDatabase().rawQuery("SELECT DISTINCT sender FROM reception_claims WHERE scope=?",new String[]{scope})){while(c.moveToNext())result.add(c.getLong(0));}return result;
    }
    synchronized long receptionCount(String scope){try(Cursor c=getReadableDatabase().rawQuery("SELECT count(*) FROM reception_claims WHERE scope=?",new String[]{scope})){c.moveToFirst();return c.getLong(0);}}
    synchronized void pruneReceptions(String scope,long before){getWritableDatabase().delete("reception_claims","scope<>? AND received<?",new String[]{scope,Long.toString(before)});}
    synchronized java.util.Set<Integer> attempted(String scope){
        java.util.Set<Integer> result=new java.util.HashSet<>();
        try(Cursor c=getReadableDatabase().rawQuery("SELECT destination FROM trace_attempts WHERE scope=?",new String[]{scope})){
            while(c.moveToNext())result.add(c.getInt(0));
        }return result;
    }
    synchronized boolean reserveTrace(JSONObject object,String scope,int destination){
        if(count()>=LIMIT)return false;
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();
        try{
            ContentValues claim=new ContentValues();claim.put("scope",scope);claim.put("destination",destination);
            if(db.insertWithOnConflict("trace_attempts",null,claim,SQLiteDatabase.CONFLICT_IGNORE)==-1)return false;
            ContentValues event=new ContentValues();event.put("id",object.optString("id"));event.put("body",object.toString());
            if(db.insertOrThrow("outbox",null,event)==-1)return false;
            db.setTransactionSuccessful();return true;
        }finally{db.endTransaction();cachedCount=-1;}
    }
    synchronized boolean add(JSONObject object) {
        if(count()>=LIMIT)return false;
        ContentValues v=new ContentValues();v.put("id",object.optString("id"));v.put("body",object.toString());
        boolean added=getWritableDatabase().insertOrThrow("outbox",null,v)!=-1;
        if(added)cachedCount++;return added;
    }
    synchronized int count(){if(cachedCount>=0)return cachedCount;try(Cursor c=getReadableDatabase().rawQuery("SELECT count(*) FROM outbox",null)){c.moveToFirst();return cachedCount=c.getInt(0);}}
    synchronized JSONArray batch()throws Exception {
        JSONArray result=new JSONArray();try(Cursor c=getReadableDatabase().rawQuery("SELECT body FROM outbox ORDER BY rowid LIMIT 10",null)){
            while(c.moveToNext())result.put(new JSONObject(c.getString(0)));
        }return result;
    }
    synchronized void acknowledge(JSONArray ids,JSONArray submitted)throws Exception {
        java.util.Set<String> sent=new java.util.HashSet<>();java.util.List<String> accepted=new java.util.ArrayList<>();
        for(int i=0;i<submitted.length();i++)sent.add(submitted.getJSONObject(i).getString("id"));
        for(int i=0;i<ids.length();i++)accepted.add(ids.getString(i));
        SurveyRules.validateAcknowledgments(sent,accepted);
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();try{
        for(int i=0;i<ids.length();i++)db.delete("outbox","id=?",new String[]{ids.optString(i)});db.setTransactionSuccessful();
    }finally{db.endTransaction();cachedCount=-1;}}
}
