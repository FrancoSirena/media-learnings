package com.streamnico.music

import android.app.PendingIntent
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaConstants
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaLibraryService.LibraryParams
import androidx.media3.session.MediaLibraryService.MediaLibrarySession
import androidx.media3.session.MediaSession
import androidx.media3.session.SessionError
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import com.google.common.util.concurrent.MoreExecutors
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * The media library Android Auto (and the phone) browse and play.
 *
 * Browse tree (tabs in the car):
 *   Playlists  -> each playlist -> songs        (pl:<name>)
 *   Mixes      -> Top played, genre mixes       (top, mix:<genre>)
 *   Recent     -> recently added albums -> songs (album:<key>)
 *   Artists    -> artist -> albums -> songs      (artist:<key>)
 * A song's media id carries where it was picked from ("song:<context>\u0001<songId>"), so tapping one
 * song plays that whole list from there. Each list starts with a "Shuffle" item.
 */
class MusicService : MediaLibraryService() {
    private lateinit var player: ExoPlayer
    private lateinit var session: MediaLibrarySession
    private lateinit var lib: Library
    private val bg = MoreExecutors.listeningDecorator(Executors.newSingleThreadExecutor())
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var loaded = false

    override fun onCreate() {
        super.onCreate()
        lib = Library(this)
        player = ExoPlayer.Builder(this)
            .setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_NETWORK)
            .build()
        player.addListener(PlayLog())
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        session = MediaLibrarySession.Builder(this, player, Callback()).setSessionActivity(open).build()
        bg.submit { ensureLoaded() }
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo) = session

    override fun onTaskRemoved(rootIntent: Intent?) {
        if (!player.playWhenReady || player.mediaItemCount == 0) stopSelf()
    }

    override fun onDestroy() {
        saveResume()
        session.release(); player.release(); bg.shutdown()
        super.onDestroy()
    }

    private fun ensureLoaded() {
        if (!loaded) { lib.load(); loaded = true }
    }

    // ------------------------------------------------------------------ items
    private val gridHints = Bundle().apply {
        putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_GRID_ITEM)
        putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
    }
    private val listHints = Bundle().apply {
        putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_BROWSABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
        putInt(MediaConstants.EXTRAS_KEY_CONTENT_STYLE_PLAYABLE, MediaConstants.EXTRAS_VALUE_CONTENT_STYLE_LIST_ITEM)
    }

    private fun folder(id: String, title: String, sub: String? = null, img: String = "", type: Int = MediaMetadata.MEDIA_TYPE_FOLDER_MIXED,
                       grid: Boolean = false): MediaItem =
        MediaItem.Builder().setMediaId(id).setMediaMetadata(
            MediaMetadata.Builder().setTitle(title).setSubtitle(sub).setArtworkUri(ArtProvider.uri(img))
                .setIsBrowsable(true).setIsPlayable(false).setMediaType(type)
                .setExtras(if (grid) gridHints else listHints).build()
        ).build()

    private fun songItem(ctx: String, s: Song): MediaItem =
        MediaItem.Builder().setMediaId("song:$ctx$SEP${s.id}").setUri(lib.streamUrl(s.id)).setMediaMetadata(
            MediaMetadata.Builder().setTitle(s.title).setArtist(s.artist).setAlbumTitle(s.album).setSubtitle(s.artist)
                .setArtworkUri(ArtProvider.uri(s.img)).setDurationMs(s.durationS * 1000L)
                .setIsBrowsable(false).setIsPlayable(true).setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC).build()
        ).build()

    private fun shuffleItem(ctx: String, n: Int, img: String): MediaItem =
        MediaItem.Builder().setMediaId("shuffle:$ctx").setMediaMetadata(
            MediaMetadata.Builder().setTitle("Shuffle").setSubtitle("$n songs").setArtworkUri(ArtProvider.uri(img))
                .setIsBrowsable(false).setIsPlayable(true).setMediaType(MediaMetadata.MEDIA_TYPE_PLAYLIST).build()
        ).build()

    /** The songs behind a list context. */
    private fun contextSongs(ctx: String): List<Song> = when {
        ctx.startsWith("pl:") -> lib.playlists[ctx.substring(3)].orEmpty().mapNotNull { lib.byId[it] }
        ctx == "top" -> lib.topPlayed.mapNotNull { lib.byId[it] }
        ctx.startsWith("mix:") -> lib.genreSongs(ctx.substring(4)).shuffled()
        ctx.startsWith("album:") -> lib.albumSongs(ctx.substring(6))
        ctx.startsWith("artistall:") -> lib.artistAlbums(ctx.substring(10)).flatMap { lib.albumSongs(it.key) }
        ctx.startsWith("q:") -> lib.search(ctx.substring(2)).third
        else -> emptyList()
    }

    private fun children(parent: String): List<MediaItem> {
        ensureLoaded()
        fun songsWithShuffle(ctx: String, songs: List<Song>) =
            (if (songs.size > 1) listOf(shuffleItem(ctx, songs.size, songs.first().img)) else emptyList()) + songs.map { songItem(ctx, it) }
        return when {
            parent == ROOT -> listOf(
                folder(TAB_PLAYLISTS, "Playlists", type = MediaMetadata.MEDIA_TYPE_FOLDER_PLAYLISTS, grid = true),
                folder(TAB_MIXES, "Mixes", type = MediaMetadata.MEDIA_TYPE_FOLDER_PLAYLISTS, grid = true),
                folder(TAB_RECENT, "Recent", type = MediaMetadata.MEDIA_TYPE_FOLDER_ALBUMS, grid = true),
                folder(TAB_ARTISTS, "Artists", type = MediaMetadata.MEDIA_TYPE_FOLDER_ARTISTS),
            )
            parent == TAB_PLAYLISTS -> lib.playlists.map { (name, ids) ->
                folder("pl:$name", name, "${ids.size} songs", ids.firstNotNullOfOrNull { lib.byId[it]?.img } ?: "",
                    MediaMetadata.MEDIA_TYPE_PLAYLIST)
            }
            parent == TAB_MIXES -> buildList {
                if (lib.topPlayed.isNotEmpty())
                    add(folder("top", "Top played", "${lib.topPlayed.size} songs", lib.byId[lib.topPlayed.first()]?.img ?: "", MediaMetadata.MEDIA_TYPE_PLAYLIST))
                for (g in lib.mixes) {
                    val gs = lib.genreSongs(g)
                    if (gs.isNotEmpty()) add(folder("mix:$g", "$g Mix", "${gs.size} songs, shuffled", gs.first { it.img.isNotEmpty() }.img, MediaMetadata.MEDIA_TYPE_PLAYLIST))
                }
            }
            parent == TAB_RECENT -> lib.recentAlbums().map { folder("album:${it.key}", it.title, it.artist, it.img, MediaMetadata.MEDIA_TYPE_ALBUM) }
            parent == TAB_ARTISTS -> lib.artists().map { (k, name) ->
                folder("artist:$k", name, null, lib.artistAlbums(k).firstOrNull()?.img ?: "", MediaMetadata.MEDIA_TYPE_ARTIST, grid = false)
            }
            parent.startsWith("artist:") -> {
                val k = parent.substring(7)
                val albums = lib.artistAlbums(k)
                val all = albums.flatMap { lib.albumSongs(it.key) }
                (if (all.size > 1) listOf(shuffleItem("artistall:$k", all.size, albums.first().img)) else emptyList()) +
                    albums.map { folder("album:${it.key}", it.title, if (it.year > 0) it.year.toString() else null, it.img, MediaMetadata.MEDIA_TYPE_ALBUM) }
            }
            parent.startsWith("pl:") || parent == "top" || parent.startsWith("mix:") || parent.startsWith("album:") ->
                songsWithShuffle(parent, contextSongs(parent).let { if (parent.startsWith("mix:")) it.sortedBy { s -> Library.norm(s.artist) } else it })
            else -> emptyList()
        }
    }

    /** Turn what the car asked to play into the real queue: whole list from the tapped song, or shuffled. */
    private fun resolve(items: List<MediaItem>, startIndex: Int, startPos: Long): MediaSession.MediaItemsWithStartPosition {
        ensureLoaded()
        if (items.size == 1) {
            val id = items[0].mediaId
            val query = items[0].requestMetadata.searchQuery
            if (id.isEmpty() && !query.isNullOrBlank()) return voice(query)
            if (id.startsWith("shuffle:")) {
                val ctx = id.substring(8)
                return MediaSession.MediaItemsWithStartPosition(contextSongs(ctx).shuffled().map { songItem(ctx, it) }, 0, C.TIME_UNSET)
            }
            if (id.startsWith("song:")) {
                val (ctx, sid) = id.substring(5).split(SEP, limit = 2).let { it[0] to it.getOrElse(1) { "" } }
                val list = contextSongs(ctx).let { if (ctx.startsWith("mix:")) it.filter { s -> s.id != sid }.let { r -> listOfNotNull(lib.byId[sid]) + r } else it }
                val at = list.indexOfFirst { it.id == sid }
                if (at >= 0) return MediaSession.MediaItemsWithStartPosition(list.map { songItem(ctx, it) }, at, startPos)
                lib.byId[sid]?.let { return MediaSession.MediaItemsWithStartPosition(listOf(songItem(ctx, it)), 0, startPos) }
            }
            if (id.startsWith("pl:") || id == "top" || id.startsWith("mix:") || id.startsWith("album:")) {
                return MediaSession.MediaItemsWithStartPosition(contextSongs(id).map { songItem(id, it) }, 0, C.TIME_UNSET)
            }
        }
        val full = items.mapNotNull { it ->
            val sid = it.mediaId.substringAfterLast(SEP).removePrefix("song:")
            lib.byId[sid]?.let { s -> songItem("q:", s) }
        }
        return MediaSession.MediaItemsWithStartPosition(full, startIndex.coerceIn(0, maxOf(0, full.size - 1)), startPos)
    }

    /** "Hey Google, play <query> on Streamnico": playlist or mix by name, then artist, album, song. */
    private fun voice(query: String): MediaSession.MediaItemsWithStartPosition {
        val q = Library.norm(query)
        val pl = lib.playlists.keys.firstOrNull { Library.norm(it) == q } ?: lib.playlists.keys.firstOrNull { Library.norm(it).contains(q) }
        if (pl != null) return MediaSession.MediaItemsWithStartPosition(contextSongs("pl:$pl").shuffled().map { songItem("pl:$pl", it) }, 0, C.TIME_UNSET)
        val mix = lib.mixes.firstOrNull { Library.norm(it) == q.removeSuffix(" mix") }
        if (mix != null) return MediaSession.MediaItemsWithStartPosition(contextSongs("mix:$mix").map { songItem("mix:$mix", it) }, 0, C.TIME_UNSET)
        val (artists, albums, songs) = lib.search(query)
        artists.firstOrNull()?.let { (k, _) ->
            val ctx = "artistall:$k"
            return MediaSession.MediaItemsWithStartPosition(contextSongs(ctx).shuffled().map { songItem(ctx, it) }, 0, C.TIME_UNSET)
        }
        albums.firstOrNull()?.let { a -> return MediaSession.MediaItemsWithStartPosition(contextSongs("album:${a.key}").map { songItem("album:${a.key}", it) }, 0, C.TIME_UNSET) }
        return MediaSession.MediaItemsWithStartPosition(songs.map { songItem("q:$query", it) }, 0, C.TIME_UNSET)
    }

    private fun <T> page(list: List<T>, page: Int, size: Int): List<T> {
        if (size <= 0 || size == Int.MAX_VALUE) return list
        val from = page.toLong() * size
        if (from >= list.size) return emptyList()
        return list.subList(from.toInt(), minOf(list.size.toLong(), from + size).toInt())
    }

    private inner class Callback : MediaLibrarySession.Callback {
        override fun onGetLibraryRoot(session: MediaLibrarySession, browser: MediaSession.ControllerInfo,
                                      params: LibraryParams?): ListenableFuture<LibraryResult<MediaItem>> {
            val extras = Bundle(gridHints).apply { putBoolean("android.media.browse.SEARCH_SUPPORTED", true) }
            val root = MediaItem.Builder().setMediaId(ROOT).setMediaMetadata(
                MediaMetadata.Builder().setTitle("Streamnico").setIsBrowsable(true).setIsPlayable(false)
                    .setMediaType(MediaMetadata.MEDIA_TYPE_FOLDER_MIXED).build()).build()
            return Futures.immediateFuture(LibraryResult.ofItem(root, LibraryParams.Builder().setExtras(extras).build()))
        }

        override fun onGetChildren(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, parentId: String,
                                   page: Int, pageSize: Int, params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            bg.submit<LibraryResult<ImmutableList<MediaItem>>> {
                LibraryResult.ofItemList(ImmutableList.copyOf(page(children(parentId), page, pageSize)), params)
            }

        override fun onGetItem(session: MediaLibrarySession, browser: MediaSession.ControllerInfo,
                               mediaId: String): ListenableFuture<LibraryResult<MediaItem>> = bg.submit<LibraryResult<MediaItem>> {
            ensureLoaded()
            val sid = mediaId.substringAfterLast(SEP)
            lib.byId[sid]?.let { LibraryResult.ofItem(songItem(mediaId.removePrefix("song:").substringBefore(SEP), it), null) }
                ?: LibraryResult.ofError(SessionError.ERROR_BAD_VALUE)
        }

        override fun onSearch(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String,
                              params: LibraryParams?): ListenableFuture<LibraryResult<Void>> = bg.submit<LibraryResult<Void>> {
            ensureLoaded()
            val (a, al, s) = lib.search(query)
            session.notifySearchResultChanged(browser, query, a.size + al.size + s.size, params)
            LibraryResult.ofVoid()
        }

        override fun onGetSearchResult(session: MediaLibrarySession, browser: MediaSession.ControllerInfo, query: String,
                                       page: Int, pageSize: Int, params: LibraryParams?): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> =
            bg.submit<LibraryResult<ImmutableList<MediaItem>>> {
                ensureLoaded()
                val (artists, albums, songs) = lib.search(query)
                val items = artists.map { (k, n) -> folder("artist:$k", n, "Artist", lib.artistAlbums(k).firstOrNull()?.img ?: "", MediaMetadata.MEDIA_TYPE_ARTIST) } +
                    albums.map { folder("album:${it.key}", it.title, it.artist, it.img, MediaMetadata.MEDIA_TYPE_ALBUM) } +
                    songs.map { songItem("q:$query", it) }
                LibraryResult.ofItemList(ImmutableList.copyOf(page(items, page, pageSize)), params)
            }

        override fun onAddMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo,
                                     mediaItems: MutableList<MediaItem>): ListenableFuture<MutableList<MediaItem>> =
            bg.submit<MutableList<MediaItem>> { resolve(mediaItems, 0, C.TIME_UNSET).mediaItems.toMutableList() }

        override fun onSetMediaItems(mediaSession: MediaSession, controller: MediaSession.ControllerInfo,
                                     mediaItems: MutableList<MediaItem>, startIndex: Int,
                                     startPositionMs: Long): ListenableFuture<MediaSession.MediaItemsWithStartPosition> =
            bg.submit<MediaSession.MediaItemsWithStartPosition> { resolve(mediaItems, startIndex, startPositionMs) }

        override fun onPlaybackResumption(mediaSession: MediaSession,
                                          controller: MediaSession.ControllerInfo): ListenableFuture<MediaSession.MediaItemsWithStartPosition> =
            bg.submit<MediaSession.MediaItemsWithStartPosition> {
                ensureLoaded()
                val (ids, idx, pos) = Prefs.resume(this@MusicService)
                val items = ids.mapNotNull { lib.byId[it] }.map { songItem("q:", it) }
                MediaSession.MediaItemsWithStartPosition(items, idx.coerceIn(0, maxOf(0, items.size - 1)), pos)
            }
    }

    // ------------------------------------------------------------------ play log
    private fun saveResume() {
        if (player.mediaItemCount == 0) return
        val ids = (0 until player.mediaItemCount).map { player.getMediaItemAt(it).mediaId.substringAfterLast(SEP) }
        Prefs.saveResume(this, ids, player.currentMediaItemIndex, player.currentPosition)
    }

    /** Logs each song to the music app's /api/play when it ends or is skipped, like the web app does. */
    private inner class PlayLog : Player.Listener {
        private var curId: String? = null
        private var curDur = 0
        private var curArtist = ""
        private var listenedMs = 0L
        private var since = 0L
        private val tick = object : Runnable {
            override fun run() { saveResume(); main.postDelayed(this, 15000) }
        }

        override fun onIsPlayingChanged(isPlaying: Boolean) {
            Log.d("StreamnicoPlay", "isPlaying=$isPlaying cur=$curId")
            val now = System.currentTimeMillis()
            if (isPlaying) { since = now; main.removeCallbacks(tick); main.postDelayed(tick, 15000) }
            else { if (since > 0) listenedMs += now - since; since = 0; main.removeCallbacks(tick); saveResume() }
        }

        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
            Log.d("StreamnicoPlay", "transition reason=$reason to=${mediaItem?.mediaId?.substringAfterLast(SEP)} cur=$curId listened=$listenedMs since=$since playing=${player.isPlaying}")
            flush()
            val sid = mediaItem?.mediaId?.substringAfterLast(SEP)
            val s = sid?.let { lib.byId[it] }
            curId = sid; curDur = s?.durationS ?: 0; curArtist = s?.artist ?: ""
            listenedMs = 0; since = if (player.isPlaying) System.currentTimeMillis() else 0
        }

        private fun flush() {
            val id = curId ?: return
            val now = System.currentTimeMillis()
            if (since > 0) { listenedMs += now - since; since = now }
            val secs = listenedMs / 1000.0
            curId = null
            if (secs < 1) return
            val base = lib.base ?: return
            val body = JSONObject().put("id", id).put("secs", secs).put("dur", curDur).put("a", curArtist).put("why", "android-auto")
            bg.submit { runCatching { Library.post("$base/api/play", body) }.onFailure { Log.w(Library.TAG, "play log: $it") } }
        }
    }

    companion object {
        const val ROOT = "root"
        const val TAB_PLAYLISTS = "tab:playlists"
        const val TAB_MIXES = "tab:mixes"
        const val TAB_RECENT = "tab:recent"
        const val TAB_ARTISTS = "tab:artists"
        const val SEP = "\u0001"
    }
}
