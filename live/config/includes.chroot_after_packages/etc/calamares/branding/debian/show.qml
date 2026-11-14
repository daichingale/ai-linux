import QtQuick 2.0;
import calamares.slideshow 1.0;

Presentation {
    id: presentation
    Timer { interval: 20000; repeat: true; running: true; onTriggered: presentation.goToNextSlide() }
    Slide {
        Image { source: "slide1.png"; width: 600; height: 360; fillMode: Image.PreserveAspectFit; anchors.centerIn: parent }
    }
}
