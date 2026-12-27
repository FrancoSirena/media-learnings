package com.streamnico.music

import android.Manifest
import android.content.ComponentName
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.ListView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.session.MediaBrowser
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.MoreExecutors
import java.util.concurrent.Executors

/** Phone screen: server addresses, a connection test, playlists to start, and a small player. The car is the main UI. */
class MainActivity : AppCompatActivity() {
    private var browserF: ListenableFuture<MediaBrowser>? = null
    private val browser get() = browserF?.takeIf { it.isDone }?.get()
    private val io = Executors.newSingleThreadExecutor()
    private lateinit var status: TextView
    private lateinit var now: TextView
    private lateinit var play: Button
    private var lists: List<MediaItem> = emptyList()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        if (Build.VERSION.SDK_INT >= 33) requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        val primary = findViewById<EditText>(R.id.primary).apply { setText(Prefs.primary(this@MainActivity)) }
        val fallback = findViewById<EditText>(R.id.fallback).apply { setText(Prefs.fallback(this@MainActivity)) }
        status = findViewById(R.id.status)
        now = findViewById(R.id.now)
        play = findViewById(R.id.play)
        findViewById<Button>(R.id.save).setOnClickListener {
            Prefs.setServers(this, primary.text.toString(), fallback.text.toString())
            test()
        }
        findViewById<Button>(R.id.prev).setOnClickListener { browser?.seekToPrevious() }
        findViewById<Button>(R.id.next).setOnClickListener { browser?.seekToNext() }
        play.setOnClickListener { browser?.let { if (it.isPlaying) it.pause() else it.play() } }
        findViewById<ListView>(R.id.lists).setOnItemClickListener { _, _, pos, _ ->
            val b = browser ?: return@setOnItemClickListener
            // a "Shuffle" item for that playlist / mix: the service expands it into the queue
            b.setMediaItem(MediaItem.Builder().setMediaId("shuffle:" + lists[pos].mediaId).build())
            b.prepare(); b.play()
        }
        test()
    }

    override fun onStart() {
        super.onStart()
        val f = MediaBrowser.Builder(this, SessionToken(this, ComponentName(this, MusicService::class.java))).buildAsync()
        browserF = f
        f.addListener({
            val b = runCatching { f.get() }.getOrNull() ?: return@addListener
            b.addListener(object : Player.Listener {
                override fun onEvents(player: Player, events: Player.Events) = showNow(player)
            })
            showNow(b)
            loadLists(b)
        }, MoreExecutors.directExecutor())
    }

    override fun onStop() {
        browserF?.let { MediaBrowser.releaseFuture(it) }
        browserF = null
        super.onStop()
    }

    private fun showNow(p: Player) = runOnUiThread {
        val m = p.mediaMetadata
        now.text = if (p.mediaItemCount == 0) "Nothing playing" else "${m.title ?: ""}\n${m.artist ?: ""}"
        play.text = if (p.isPlaying) "Pause" else "Play"
    }

    private fun loadLists(b: MediaBrowser) {
        val out = ArrayList<MediaItem>()
        fun more(ids: List<String>) {
            if (ids.isEmpty()) { lists = out; runOnUiThread {
                findViewById<ListView>(R.id.lists).adapter = ArrayAdapter(this, android.R.layout.simple_list_item_1,
                    out.map { "▶  " + (it.mediaMetadata.title ?: it.mediaId) })
            }; return }
            val f = b.getChildren(ids.first(), 0, 200, null)
            f.addListener({
                runCatching { f.get().value }.getOrNull()?.let { out.addAll(it.filter { i -> i.mediaMetadata.isBrowsable == true }) }
                more(ids.drop(1))
            }, MoreExecutors.directExecutor())
        }
        more(listOf(MusicService.TAB_PLAYLISTS, MusicService.TAB_MIXES))
    }

    private fun test() {
        status.text = "Connecting…"
        io.execute {
            val lib = Library(this)
            val ok = lib.load()
            runOnUiThread {
                status.text = if (ok) "Connected to ${lib.base}: ${lib.songs.size} songs, ${lib.playlists.size} playlists"
                else "Can't reach the server (is Tailscale on?). Using the saved library: ${lib.songs.size} songs"
                status.visibility = View.VISIBLE
            }
        }
    }

    @Suppress("unused") private fun title(m: MediaMetadata) = m.title
}
