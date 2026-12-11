import QtQuick
import QtMultimedia

Item {
    property alias source: player.source
    property alias position: player.position
    property alias duration: player.duration
    property alias seekable: player.seekable
    property alias volume: audioOutput.volume
    readonly property bool playing: player.playbackState === MediaPlayer.PlayingState
    signal playbackFailed(string message)

    function play() { player.play() }
    function pause() { player.pause() }
    function stop() { player.stop() }

    AudioOutput { id: audioOutput }
    MediaPlayer {
        id: player
        audioOutput: audioOutput
        onErrorOccurred: function(error, errorString) { playbackFailed(errorString) }
    }
}
