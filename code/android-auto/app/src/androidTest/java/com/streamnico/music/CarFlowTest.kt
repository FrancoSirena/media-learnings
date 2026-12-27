package com.streamnico.music

import android.content.ComponentName
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.media3.common.MediaItem
import androidx.media3.session.MediaBrowser
import androidx.media3.session.SessionToken
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.Callable
import java.util.concurrent.FutureTask
import java.util.concurrent.TimeUnit

/**
 * Drives the app the way Android Auto does (a MediaBrowser connected to MusicService), against the
 * real music app. The server address comes from the instrumentation argument "server".
 */
@RunWith(AndroidJUnit4::class)
class CarFlowTest {
    private val inst = InstrumentationRegistry.getInstrumentation()
    private val ctx = inst.targetContext
    private val main = Handler(Looper.getMainLooper())

    private fun <T> onMain(f: () -> T): T { val t = FutureTask(Callable { f() }); main.post(t); return t.get(60, TimeUnit.SECONDS) }
    private fun log(s: String) = Log.i("CarFlowTest", s)

    @Test
    fun browseSearchPlay() {
        val server = InstrumentationRegistry.getArguments().getString("server") ?: "http://10.0.2.2:18091"
        Prefs.setServers(ctx, server, "")
        val b: MediaBrowser = onMain {
            MediaBrowser.Builder(ctx, SessionToken(ctx, ComponentName(ctx, MusicService::class.java)))
                .setApplicationLooper(Looper.getMainLooper()).buildAsync()
        }.get(60, TimeUnit.SECONDS)

        fun kids(id: String): List<MediaItem> = onMain { b.getChildren(id, 0, 500, null) }.get(60, TimeUnit.SECONDS).value!!

        val root = onMain { b.getLibraryRoot(null) }.get(30, TimeUnit.SECONDS)
        log("root=${root.value?.mediaId} search=${root.params?.extras?.getBoolean("android.media.browse.SEARCH_SUPPORTED")}")
        val tabs = kids(root.value!!.mediaId)
        log("tabs=" + tabs.map { it.mediaMetadata.title })
        assertEquals(listOf("Playlists", "Mixes", "Recent", "Artists"), tabs.map { it.mediaMetadata.title.toString() })

        val pls = kids("tab:playlists"); log("playlists=${pls.size}: " + pls.map { "${it.mediaMetadata.title} (${it.mediaMetadata.subtitle})" })
        assertTrue(pls.size >= 10)
        val mixes = kids("tab:mixes"); log("mixes=" + mixes.map { it.mediaMetadata.title })
        val recent = kids("tab:recent"); log("recent=${recent.size} first=${recent.firstOrNull()?.mediaMetadata?.title}")
        val artists = kids("tab:artists"); log("artists=${artists.size}")
        assertTrue(recent.isNotEmpty() && artists.isNotEmpty() && mixes.isNotEmpty())

        val brm = pls.first { it.mediaMetadata.title.toString() == "BR Metal" }
        val songs = kids(brm.mediaId)
        log("BR Metal items=${songs.size} first=${songs[0].mediaMetadata.title}, then ${songs[1].mediaMetadata.title} - ${songs[1].mediaMetadata.artist}")
        assertEquals("Shuffle", songs[0].mediaMetadata.title.toString())

        // artwork through the content provider, as the car loads it
        val art = songs[1].mediaMetadata.artworkUri!!
        val bytes = ctx.contentResolver.openInputStream(art)!!.use { it.readBytes().size }
        log("artwork $art -> $bytes bytes"); assertTrue(bytes > 1000)

        // tap the 4th song: the whole playlist is queued from there
        val tapped = songs[4]
        onMain { b.setMediaItem(tapped); b.prepare(); b.play() }
        var ok = false
        for (i in 0 until 40) { Thread.sleep(500); if (onMain { b.isPlaying && b.currentPosition > 2000 }) { ok = true; break } }
        val st = onMain { Triple(b.mediaItemCount, b.currentMediaItemIndex, b.mediaMetadata.title.toString()) }
        log("playing=$ok queue=${st.first} index=${st.second} now=${st.third} (tapped ${tapped.mediaMetadata.title})")
        assertTrue(ok); assertEquals(songs.size - 1, st.first); assertEquals(3, st.second)
        assertEquals(tapped.mediaMetadata.title.toString(), st.third)

        onMain { b.seekToNextMediaItem() }; Thread.sleep(3000)
        log("after next: index=${onMain { b.currentMediaItemIndex }} now=${onMain { b.mediaMetadata.title }}")
        assertEquals(4, onMain { b.currentMediaItemIndex })
        onMain { b.seekTo(60_000) }; Thread.sleep(2500)
        log("after seek to 60s: pos=${onMain { b.currentPosition }}")
        assertTrue(onMain { b.currentPosition } >= 59_000)

        // search, as the car's search button does
        onMain { b.search("angra", null) }.get(30, TimeUnit.SECONDS)
        val res = onMain { b.getSearchResult("angra", 0, 100, null) }.get(30, TimeUnit.SECONDS).value!!
        log("search angra -> ${res.size}: " + res.take(6).map { it.mediaMetadata.title })
        assertTrue(res.isNotEmpty())

        // voice: "play BR Metal on Streamnico" arrives as a search query with no media id
        val voice = MediaItem.Builder().setRequestMetadata(MediaItem.RequestMetadata.Builder().setSearchQuery("br metal").build()).build()
        onMain { b.setMediaItem(voice); b.prepare(); b.play() }
        ok = false
        for (i in 0 until 40) { Thread.sleep(500); if (onMain { b.isPlaying && b.mediaItemCount > 1 }) { ok = true; break } }
        log("voice 'br metal': playing=$ok queue=${onMain { b.mediaItemCount }} now=${onMain { b.mediaMetadata.title }} - ${onMain { b.mediaMetadata.artist }}")
        assertTrue(ok)

        onMain { b.stop(); b.clearMediaItems() }
        onMain { b.release() }
        log("DONE")
    }
}
