package com.streamnico.music

import android.content.Context

/**
 * Server addresses, tried in order. Default: the server's Tailscale name (works at home and in the
 * car while Tailscale is on), then the home-network address (works at home without Tailscale).
 */
object Prefs {
    private const val FILE = "streamnico"
    const val DEFAULT_PRIMARY = "http://streamnico:8091"
    const val DEFAULT_FALLBACK = "http://192.168.68.81:8091"

    private fun p(c: Context) = c.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    fun primary(c: Context) = p(c).getString("primary", DEFAULT_PRIMARY)!!
    fun fallback(c: Context) = p(c).getString("fallback", DEFAULT_FALLBACK)!!
    fun servers(c: Context) = listOf(primary(c), fallback(c)).map { it.trim().trimEnd('/') }.filter { it.isNotEmpty() }.distinct()
    fun setServers(c: Context, primary: String, fallback: String) =
        p(c).edit().putString("primary", primary.trim()).putString("fallback", fallback.trim()).apply()

    fun lastBase(c: Context): String? = p(c).getString("lastBase", null)
    fun setLastBase(c: Context, b: String) = p(c).edit().putString("lastBase", b).apply()

    /** What was playing, for "resume" from the car's media screen. */
    fun saveResume(c: Context, ids: List<String>, index: Int, posMs: Long) =
        p(c).edit().putString("resumeIds", ids.joinToString(",")).putInt("resumeIndex", index).putLong("resumePos", posMs).apply()
    fun resume(c: Context): Triple<List<String>, Int, Long> {
        val ids = p(c).getString("resumeIds", "")!!.split(",").filter { it.isNotEmpty() }
        return Triple(ids, p(c).getInt("resumeIndex", 0), p(c).getLong("resumePos", 0))
    }
}
