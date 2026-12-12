import QtQuick
import QtMultimedia

Item {
    id: playback
    property alias source: player.source
    property alias position: player.position
    property alias duration: player.duration
    property alias seekable: player.seekable
    property alias volume: speaker.volume
    readonly property bool playing: player.playbackState === MediaPlayer.PlayingState
    signal playbackFailed(string message)

    function play() { player.play() }
    function pause() { player.pause() }
    function stop() { player.stop() }
    function playFile(url) {
        player.source = url
        player.play()
    }

    MediaPlayer {
        id: player
        audioOutput: AudioOutput { id: speaker }
        onErrorOccurred: function(error, errorString) { playback.playbackFailed(errorString) }
    }
}
