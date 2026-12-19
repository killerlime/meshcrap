package org.meshcrap.survey;

/** Live receive evidence never depends on a sender's position or payload decryption. */
final class ReceptionPolicy {
    private ReceptionPolicy() {}
    static boolean current(long sender,long own,long packet,long received,long now,long since,boolean mqtt,int channel,boolean encrypted,int transport){
        return !mqtt&&transport>=0&&transport<=4&&sender!=own&&SurveyRules.validId(sender)&&packet>0&&packet<=0xffffffffL
            &&since>0&&received>=since&&received<=now&&now-received<=120&&channel>=0&&channel<=(encrypted?255:7);
    }
    static long fixDelta(long fix,long received,long now){
        return fix>0&&fix<=now&&received>0&&now-fix<=SurveyRules.POSITION_MAX_AGE_SECONDS?Math.abs(fix-received):Long.MAX_VALUE;
    }
    static long fixScore(long fix,long received,long now,boolean phone,double accuracy){
        long delta=fixDelta(fix,received,now);if(delta==Long.MAX_VALUE)return delta;
        boolean precise=phone&&Double.isFinite(accuracy)&&accuracy>=0&&accuracy<=100&&delta<=15;
        return precise?delta:1_000_000+delta;
    }
    static String identity(String scope,long sender,long packet,int channel,long received){
        return java.util.UUID.nameUUIDFromBytes((scope+":"+sender+":"+packet+":"+channel+":"+received).getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString();
    }
    static Integer rssi(int value){return value>=-200&&value<0?value:null;}
    static Float snr(float value,int rssi){return Float.isFinite(value)&&Math.abs(value)<=100&&(rssi(rssi)!=null||value!=0)?value:null;}
}
