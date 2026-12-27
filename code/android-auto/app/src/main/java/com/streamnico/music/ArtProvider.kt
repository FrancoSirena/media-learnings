package com.streamnico.music

import android.content.ContentProvider
import android.content.ContentValues
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.util.Base64
import android.util.Log
import java.io.File
import java.io.FileNotFoundException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * content://com.streamnico.music.art/<cover key, base64url> -> the cover from the music app (/img/<id>?s=300,
 * or /dzcover for Deezer covers), cached in the app's cache folder. Android Auto reads covers through content:// URIs.
 */
class ArtProvider : ContentProvider() {
    override fun onCreate() = true

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val c = context ?: throw FileNotFoundException()
        // the path is the cover key, base64url: a library image id, or "dz:<artist>|<album>" for a Deezer cover
        val key = runCatching { String(Base64.decode(uri.lastPathSegment ?: "", Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)) }
            .getOrNull().orEmpty()
        if (key.isEmpty()) throw FileNotFoundException(uri.toString())
        // Deezer keys are already URL-encoded in the library (e.g. "dz:Sepultura%7CRoots"); pass them on as the web app does
        val path = if (key.startsWith("dz:")) "/dzcover?q=" + key.substring(3).replace(" ", "%20")
                   else "/img/" + key.filter { it.isLetterOrDigit() } + "?s=300"
        val name = MessageDigest.getInstance("SHA-1").digest(key.toByteArray()).joinToString("") { "%02x".format(it) }
        val dir = File(c.cacheDir, "art").apply { mkdirs() }
        val f = File(dir, "$name.jpg")
        if (!f.exists() || f.length() == 0L) {
            val tmp = File(dir, "$name.tmp")
            var ok = false
            for (b in listOfNotNull(Prefs.lastBase(c)) + Prefs.servers(c)) {
                try {
                    var conn = URL(b + path).openConnection() as HttpURLConnection
                    conn.connectTimeout = 4000; conn.readTimeout = 8000
                    if (conn.responseCode in 301..308) {
                        // /dzcover redirects to Deezer's https CDN; HttpURLConnection won't follow http -> https itself
                        val loc = conn.getHeaderField("Location").replace("1000x1000", "300x300")
                        conn.disconnect()
                        conn = URL(loc).openConnection() as HttpURLConnection
                        conn.connectTimeout = 4000; conn.readTimeout = 8000
                    }
                    try {
                        if (conn.responseCode == 200) {
                            conn.inputStream.use { inp -> tmp.outputStream().use { inp.copyTo(it) } }
                            ok = tmp.renameTo(f)
                        }
                    } finally { conn.disconnect() }
                    if (ok) break
                } catch (e: Exception) {
                    Log.w("StreamnicoArt", "$b: $e")
                }
            }
            if (!ok) throw FileNotFoundException(uri.toString())
        }
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun getType(uri: Uri) = "image/jpeg"
    override fun query(uri: Uri, p: Array<out String>?, s: String?, a: Array<out String>?, o: String?) = null
    override fun insert(uri: Uri, values: ContentValues?) = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0

    companion object {
        fun uri(img: String): Uri? = if (img.isEmpty()) null else Uri.parse("content://com.streamnico.music.art/" +
            Base64.encodeToString(img.toByteArray(), Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING))
    }
}
