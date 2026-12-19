package org.meshcrap.survey;

/** Passive discovery selects targets; a traceroute never discovers a candidate. */
final class DiscoveryPolicy {
    static final long DEFAULT_WINDOW_SECONDS=86400;
    private DiscoveryPolicy() {}
    static boolean validWindow(long seconds) { return seconds>=300&&seconds<=7*86400; }
    static boolean recent(long observed,long now,long window) {
        // Do not turn a cache download, unknown timestamp or future clock into fresh RF.
        return validWindow(window)&&observed>0&&observed<=now&&now-observed<=window;
    }
    static boolean eligible(long destination,long own,boolean viaMqtt,long observed,long now,long window,boolean attempted) {
        return SurveyRules.validId(destination)&&destination!=own&&!viaMqtt&&!attempted&&recent(observed,now,window);
    }
    static String label(long seconds) {
        return seconds%86400==0?(seconds/86400)+" day"+(seconds==86400?"":"s"):
            seconds%3600==0?(seconds/3600)+" hour"+(seconds==3600?"":"s"):(seconds/60)+" minutes";
    }
}
