package com.streamnico.music

import android.content.Context
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.text.Normalizer

/** One song from the music app's /api/library. */
data class Song(
    val id: String, val title: String, val artist: String, val album: String, val albumKey: String,
    val img: String, val durationS: Int, val genre: String, val track: Int, val disc: Int, val year: Int,
)

data class Album(val key: String, val title: String, val artist: String, val artistKey: String,
                 val year: Int, val img: String, val added: String)

/**
 * The music app's library, cached on the phone so the car can browse right away (even before the
 * network is up). Everything is read from the music app (server.py on :8091):
 * /api/library (songs, albums), /api/state (playlists), /api/home (top played, mixes).
 */
class Library(private val ctx: Context) {
    @Volatile var songs: List<Song> = emptyList(); private set
    @Volatile var albums: List<Album> = emptyList(); private set
    @Volatile var playlists: LinkedHashMap<String, List<String>> = LinkedHashMap(); private set
    @Volatile var topPlayed: List<String> = emptyList(); private set
    @Volatile var mixes: List<String> = emptyList(); private set
    @Volatile var byId: Map<String, Song> = emptyMap(); private set
    @Volatile var base: String? = null; private set     // the server address that answered

    private val cache = File(ctx.filesDir, "library.json")

    /** Load the cached copy (fast), then refresh from the server. Returns true if the server answered. */
    fun load(): Boolean {
        if (songs.isEmpty() && cache.exists()) {
            runCatching { parse(JSONObject(cache.readText())) }.onFailure { Log.w(TAG, "cache: $it") }
        }
        for (b in Prefs.servers(ctx)) {
            try {
                val lib = get("$b/api/library", 6000)
                val st = get("$b/api/state", 6000)
                val home = get("$b/api/home", 6000)
                val all = JSONObject().put("library", JSONObject(lib)).put("state", JSONObject(st)).put("home", JSONObject(home))
                parse(all)
                cache.writeText(all.toString())
                base = b
                Prefs.setLastBase(ctx, b)
                Log.i(TAG, "library from $b: ${songs.size} songs, ${albums.size} albums, ${playlists.size} playlists")
                return true
            } catch (e: Exception) {
                Log.w(TAG, "server $b: $e")
            }
        }
        if (base == null) base = Prefs.lastBase(ctx)
        return false
    }

    private fun parse(all: JSONObject) {
        val lib = all.getJSONObject("library")
        val s = ArrayList<Song>()
        val sa = lib.getJSONArray("songs")
        for (i in 0 until sa.length()) {
            val o = sa.getJSONObject(i)
            s += Song(o.getString("id"), o.optString("t"), o.optString("a"), o.optString("al"), o.optString("alk"),
                o.optString("img"), o.optInt("d"), o.optString("g"), o.optInt("n"), o.optInt("disc", 1), o.optInt("y"))
        }
        val al = ArrayList<Album>()
        val aa = lib.getJSONArray("albums")
        for (i in 0 until aa.length()) {
            val o = aa.getJSONObject(i)
            al += Album(o.getString("k"), o.optString("t"), o.optString("a"), o.optString("ak"), o.optInt("y"),
                o.optString("img"), o.optString("added"))
        }
        val pls = LinkedHashMap<String, List<String>>()
        all.optJSONObject("state")?.optJSONObject("playlists")?.let { p ->
            for (name in p.keys()) pls[name] = p.getJSONArray(name).strings()
        }
        val home = all.optJSONObject("home") ?: JSONObject()
        songs = s; albums = al; playlists = pls
        topPlayed = home.optJSONArray("topPlayed")?.strings() ?: emptyList()
        mixes = home.optJSONArray("mixes")?.strings() ?: emptyList()
        byId = s.associateBy { it.id }
    }

    fun albumSongs(key: String) = songs.filter { it.albumKey == key }.sortedWith(compareBy({ it.disc }, { it.track }))
    fun artistAlbums(ak: String) = albums.filter { it.artistKey == ak }.sortedByDescending { it.year }
    fun genreSongs(g: String) = songs.filter { it.genre == g }
    fun artists(): List<Pair<String, String>> =
        albums.groupBy { it.artistKey }.map { (k, v) -> k to v.first().artist }.sortedBy { norm(it.second) }
    fun recentAlbums(n: Int = 40) = albums.sortedByDescending { it.added }.take(n)

    /** Simple accent-insensitive search over songs, albums and artists. */
    fun search(q: String): Triple<List<Pair<String, String>>, List<Album>, List<Song>> {
        val words = norm(q).split(" ").filter { it.isNotBlank() }
        if (words.isEmpty()) return Triple(emptyList(), emptyList(), emptyList())
        fun hit(vararg f: String): Boolean { val h = norm(f.joinToString(" ")); return words.all { h.contains(it) } }
        val ar = artists().filter { hit(it.second) }.take(10)
        val al = albums.filter { hit(it.title, it.artist) }.take(20)
        val so = songs.filter { hit(it.title, it.artist) }.take(50)
        return Triple(ar, al, so)
    }

    fun streamUrl(id: String) = "${base ?: Prefs.servers(ctx).first()}/stream/$id"

    companion object {
        const val TAG = "StreamnicoLib"
        fun norm(s: String): String =
            Normalizer.normalize(s.lowercase(), Normalizer.Form.NFD).replace(Regex("\\p{M}+"), "")
                .replace(Regex("[^a-z0-9 ]"), " ").replace(Regex(" +"), " ").trim()

        fun get(url: String, timeout: Int): String {
            val c = URL(url).openConnection() as HttpURLConnection
            c.connectTimeout = timeout; c.readTimeout = timeout * 3
            try {
                if (c.responseCode != 200) throw RuntimeException("HTTP ${c.responseCode}")
                return c.inputStream.bufferedReader().readText()
            } finally { c.disconnect() }
        }

        fun post(url: String, body: JSONObject) {
            val c = URL(url).openConnection() as HttpURLConnection
            c.connectTimeout = 5000; c.readTimeout = 5000
            c.requestMethod = "POST"; c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            try {
                c.outputStream.use { it.write(body.toString().toByteArray()) }
                c.responseCode
            } finally { c.disconnect() }
        }

        private fun JSONArray.strings() = (0 until length()).map { getString(it) }
    }
}
