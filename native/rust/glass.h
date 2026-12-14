#pragma once

#include <QtWidgets/QtWidgets>
#include <cmath>

namespace glass {

// All coordinates are in logical pixels. Keep the wallpaper local to the app,
// so the lens never needs to sample the user's desktop or other windows.
inline QImage backdrop(QSize size, qreal dpi, bool dark) {
    QImage image(size * dpi, QImage::Format_RGB32);
    image.setDevicePixelRatio(dpi);
    QPainter p(&image);
    p.setRenderHint(QPainter::Antialiasing);
    p.scale(size.width() / 780., size.height() / 650.);
    QLinearGradient sky(110, 0, 600, 650);
    sky.setColorAt(0, QColor(dark ? "#0b1938" : "#e7f6ff"));
    sky.setColorAt(.43, QColor(dark ? "#204998" : "#80c8fa"));
    sky.setColorAt(.74, QColor(dark ? "#412c81" : "#a29bff"));
    sky.setColorAt(1, QColor(dark ? "#0b1738" : "#c3dcff"));
    p.fillRect(QRectF(-1,-1,782,652), sky);
    auto glow = [&](int x, int y, int radius, QColor tint) {
        QRadialGradient light(x, y, radius);
        light.setColorAt(0, tint);
        tint.setAlpha(0);
        light.setColorAt(1, tint);
        p.fillRect(QRectF(-1,-1,782,652), light);
    };
    glow(480, 30, 360, QColor(dark ? "#684f52d0" : "#ffc5c4ff"));
    glow(815, 220, 300, QColor(dark ? "#087ca4" : "#78ffff"));
    // Layered wavefronts continue across the gaps and through the glass.
    auto wave = [&](QPointF a, QPointF b, QPointF c, QPointF d,
                    QColor rim, QColor mid, QColor deep) {
        QPainterPath path(a);
        path.cubicTo(b,c,d);
        path.lineTo(d.x(), 660);
        path.lineTo(a.x(), 660);
        path.closeSubpath();
        QLinearGradient g(240, 130, 580, 600);
        g.setColorAt(0, rim);
        g.setColorAt(.5, mid);
        g.setColorAt(1, deep);
        p.fillPath(path, g);
    };
    wave({-5,182},{290,640},{620,90},{785,37},
         QColor(dark ? "#2d73bc" : "#a1edff"), QColor(dark ? "#413aa2" : "#767fff"), QColor(dark ? "#111338" : "#d6a3ff"));
    wave({-5,204},{285,610},{620,120},{785,58},
         QColor(dark ? "#172654" : "#d0e9ff"), QColor(dark ? "#125aae" : "#4e9eff"), QColor(dark ? "#402272" : "#ccacff"));
    wave({-5,278},{340,636},{575,128},{785,140},
         QColor(dark ? "#0b1630" : "#f3fcff"), QColor(dark ? "#172e77" : "#99d9ff"), QColor(dark ? "#423286" : "#a69afa"));
    wave({-5,470},{310,260},{416,680},{785,341},
         QColor(dark ? "#0d5266" : "#89fafa"), QColor(dark ? "#392f85" : "#afa1ff"), QColor(dark ? "#095eb4" : "#77c7ff"));
    wave({-5,499},{220,298},{486,700},{785,388},
         QColor(dark ? "#12386c" : "#72cfff"), QColor(dark ? "#1c2157" : "#a4bcff"), QColor(dark ? "#102139" : "#ddfaff"));
    glow(64, 649, 420, QColor(dark ? "#070e23" : "#dae9ff"));
    glow(305, 278, 250, QColor(dark ? "#8309396c" : "#a3dbffff"));
    glow(740, 520, 240, QColor(dark ? "#6900a3ce" : "#87c9ffff"));
    glow(615, 183, 201, QColor(dark ? "#9507b9f7" : "#ab65fcff"));
    glow(383, 58, 180, QColor(dark ? "#983a189d" : "#b2b59aff"));
    // Soften the wallpaper before refraction so thinner glass stays legible.
    p.fillRect(QRectF(-1,-1,782,652),dark ? QColor(14,28,49,94) : QColor(241,248,255,126));
    return image;
}

class Wallpaper : public QWidget {
    QImage scene;
    bool night = false;
public:
    const QImage& background() {
        const bool dark = property("night").toBool();
        const auto dpi = devicePixelRatioF();
        if (night != dark || scene.size() != size() * dpi || scene.devicePixelRatio() != dpi) {
            scene = backdrop(size(), dpi, dark);
            night = dark;
        }
        return scene;
    }
    void paintEvent(QPaintEvent* event) override {
        QPainter p(this);
        p.drawImage(QPoint(), background());
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);
        for (auto frame : findChildren<QFrame*>()) {
            if (!frame->isVisibleTo(this) || !frame->property("glassPanel").toBool()) continue;
            QRectF box(frame->mapTo(this,QPoint()),frame->size());
            if (box.adjusted(28,28,-28,-28).contains(event->rect())) continue;
            for (int i=9; i>0; --i) {
                p.setBrush(QColor(7,27,79,night ? 2 : 1));
                p.drawRoundedRect(box.adjusted(-i,3-i,i,3+i),28+i,28+i);
            }
        }
    }
};

// Sample a softened image through a rounded lens. Only the curved rim bends
// light. Cache this pass so chart refreshes and pointer motion stay cheap.
inline QImage lens(const QImage& scene, QRect area, qreal radius) {
    const auto dpi = scene.devicePixelRatio();
    const QImage soft = scene.scaled(scene.size() / qRound(10*dpi), Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                             .scaled(scene.size(), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
    const QPoint origin = area.topLeft() * dpi;
    QImage result(area.size() * dpi, QImage::Format_RGB32);
    result.setDevicePixelRatio(dpi);
    const double cx = result.width() / 2., cy = result.height() / 2.;
    const double r = radius * dpi, rim = 7 * dpi;
    for (int y = 0; y < result.height(); ++y) {
        auto row = reinterpret_cast<QRgb*>(result.scanLine(y));
        for (int x = 0; x < result.width(); ++x) {
            const double dx = x + .5 - cx, dy = y + .5 - cy;
            const double nx = std::max(0., std::abs(dx) - cx + r);
            const double ny = std::max(0., std::abs(dy) - cy + r);
            double sx = x + origin.x(), sy = y + origin.y();
            const double length = std::sqrt(nx*nx + ny*ny);
            if (length > r - rim) {
                const double t = std::min(1., (length - r + rim) / rim);
                const double bend = 2.0 * rim * t*t / length;
                sx -= std::copysign(nx * bend, dx);
                sy -= std::copysign(ny * bend, dy);
            }
            const int iy = qBound(0, qRound(sy), soft.height()-1);
            row[x] = reinterpret_cast<const QRgb*>(soft.constScanLine(iy))[qBound(0, qRound(sx), soft.width()-1)];
        }
    }
    return result;
}

// A fan of fine sound waves passes behind the ear clips.
inline void soundWaves(QPainter& p, QRectF box, bool dark) {
    p.save();
    QPainterPath mask;
    mask.addRoundedRect(box,28,28);
    p.setClipPath(mask);
    p.setBrush(Qt::NoBrush);
    p.setOpacity(dark ? .62 : .80);
    p.translate(box.right()-465,0);
    QLinearGradient glow(0,0,470,0);
    glow.setColorAt(0, QColor(140,219,255,0));
    glow.setColorAt(.32, QColor(dark ? "#8498bcff" : "#99ffffff"));
    glow.setColorAt(.60, QColor(245,252,255,172));
    glow.setColorAt(.86, QColor(dark ? "#768fefff" : "#93ffffff"));
    glow.setColorAt(1, QColor(214,254,255,202));
    for (int i=0;i<22;++i) {
        QPainterPath line(QPointF(0,99+i*2));
        line.cubicTo(135,140-i*6,171,1+i*9,302,82+i*1.8);
        line.cubicTo(373,126-i*2.1,416,140-i*3.2,478,67-i*2.5);
        p.setPen(QPen(glow,(i==0 || i==21) ? 1.1 : .55));
        p.drawPath(line);
    }
    p.restore();
}

class Surface : public QFrame {
    QPixmap material;
    QRect area;
    bool night = false;
    QPointF light{-500,-500};
    const bool popup;
    qreal radius() const { return popup ? 24 : 28; }

    void rebuild(bool dark, QRect bounds) {
        const auto dpi = devicePixelRatioF();
        const bool hero = objectName() == "hero";
        auto wallpaper = dynamic_cast<Wallpaper*>(window());
        const auto source = wallpaper ? wallpaper->background() : backdrop(size(), dpi, dark);
        const QImage image = lens(source, bounds, radius());
        material = QPixmap(image.size());
        material.setDevicePixelRatio(dpi);
        material.fill(Qt::transparent);
        QPainter p(&material);
        p.setRenderHint(QPainter::Antialiasing);
        QRectF box = QRectF(rect()).adjusted(.75,.75,-.75,-.75);
        QBrush texture(image);
        p.setBrush(texture);
        p.setPen(Qt::NoPen);
        p.drawRoundedRect(box,radius(),radius());
        QLinearGradient frost(0,0,width(),height()*.6);
        frost.setColorAt(0, dark ? QColor(19,32,57,105) : QColor(255,255,255,128));
        frost.setColorAt(1, dark ? QColor(9,19,40,hero ? 28 : 106) : QColor(248,252,255,hero ? 28 : 110));
        p.setBrush(frost);
        p.drawRoundedRect(box,radius(),radius());
        if (hero) soundWaves(p, box, dark);
        // Keep a single hairline highlight around the glass.
        QLinearGradient edge(0,0,width()*.32,height());
        edge.setColorAt(0, QColor(255,255,255,dark ? 170 : 255));
        edge.setColorAt(.26, QColor(255,255,255,dark ? 54 : 185));
        edge.setColorAt(.58, QColor(210,245,255,dark ? 28 : 75));
        edge.setColorAt(1, QColor(255,255,255,dark ? 92 : 235));
        p.setBrush(Qt::NoBrush);
        p.setPen(QPen(edge,1));
        p.drawRoundedRect(box,radius(),radius());
        area = bounds;
        night = dark;
    }
public:
    explicit Surface(bool quick = false)
        : QFrame(nullptr, quick ? Qt::Popup | Qt::FramelessWindowHint | Qt::NoDropShadowWindowHint : Qt::WindowFlags()),
          popup(quick) {
        setAttribute(Qt::WA_Hover);
        setProperty("glassPanel", !popup);
        if (popup) {
            setAttribute(Qt::WA_TranslucentBackground);
            setFixedWidth(360);
        }
    }
    void hideEvent(QHideEvent* e) override {
        light = {-500,-500};
        QFrame::hideEvent(e);
    }
    bool event(QEvent* e) override {
        if (e->type() == QEvent::HoverMove || e->type() == QEvent::HoverLeave) {
            const auto prev = light;
            light = e->type() == QEvent::HoverLeave ? QPointF(-500,-500)
                                                   : static_cast<QHoverEvent*>(e)->position();
            for (const auto pos : {prev,light})
                update(QRect(pos.toPoint(),QSize()).adjusted(-145,-145,145,145));
        }
        return QFrame::event(e);
    }
    void paintEvent(QPaintEvent*) override {
        const bool dark = window()->property("night").toBool();
        const QRect bounds(mapTo(window(),QPoint()),size());
        if (night != dark || area != bounds || material.devicePixelRatio() != devicePixelRatioF())
            rebuild(dark,bounds);
        QPainter p(this);
        if (popup) p.setOpacity(.9);
        p.drawPixmap(0,0,material);
        if (light.x() < 0) return;
        p.setRenderHint(QPainter::Antialiasing);
        QRadialGradient sheen(light,140);
        sheen.setColorAt(0,QColor(255,255,255,dark ? 14 : 40));
        sheen.setColorAt(1,QColor(255,255,255,0));
        p.setBrush(sheen);
        sheen.setColorAt(0,QColor(255,255,255,170));
        p.setPen(QPen(sheen,1));
        p.drawRoundedRect(QRectF(rect()).adjusted(1,1,-1,-1),radius(),radius());
    }
};

// Both actions use the same pair of diagonal links. The smaller glyphs
// need extra clearance between the middle stroke and the open ends.
inline void chain(QPainter& p, const QColor& ink, bool joined, qreal weight = 1.85) {
    p.save();
    p.rotate(-45);
    p.setBrush(Qt::NoBrush);
    QPainterPath link;
    if (joined) {
        link.moveTo(1.15,-2.05);
        link.quadTo(1.6,-2.7,2.7,-2.7);
    } else link.moveTo(2.2,-2.7);
    link.lineTo(6.3,-2.7);
    link.quadTo(8.2,-2.7,8.2,-.8);
    link.lineTo(8.2,.8);
    link.quadTo(8.2,2.7,6.3,2.7);
    if (joined) {
        link.lineTo(2.7,2.7);
        link.quadTo(1.6,2.7,1.15,2.05);
    } else {
        link.lineTo(2.2,2.7);
        p.setPen(QPen(ink,1.15,Qt::SolidLine,Qt::RoundCap));
        for (int side=0; side<2; ++side) {
            p.drawLine(QPointF(0,-5),QPointF(0,-8));
            p.drawLine(QPointF(-2.5,-4.7),QPointF(-4.1,-6.3));
            p.drawLine(QPointF(2.5,-4.7),QPointF(4.1,-6.3));
            p.rotate(180);
        }
    }
    p.setPen(QPen(ink,weight,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
    if (joined) p.drawLine(QPointF(-3.85,0),QPointF(3.85,0));
    p.drawPath(link);
    p.rotate(180);
    p.drawPath(link);
    p.restore();
}

// This layer is a status illustration. Only the connection controls are interactive.
class LinkOverlay final : public QWidget {
public:
    explicit LinkOverlay(QWidget* parent) : QWidget(parent) {
        setAttribute(Qt::WA_TransparentForMouseEvents);
        setAccessibleName("暂无实时码率");
    }
    void paintEvent(QPaintEvent*) override {
        const bool dark = window()->property("night").toBool();
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);
        p.setBrush(dark ? QColor(16,34,61,65) : QColor(245,251,255,85));
        p.drawRoundedRect(QRectF(rect()).adjusted(1,1,-1,-1),27,27);
        p.translate(QRectF(rect()).center());
        p.scale(5,5);
        p.setOpacity(.72);
        chain(p, QColor(dark ? "#b3dfff" : "#4471ad"), true, 1.45);
    }
};

class Monitor final : public Surface {
    QGraphicsBlurEffect* blur;
    void resizeEvent(QResizeEvent* event) override {
        Surface::resizeEvent(event);
        overlay->setGeometry(rect());
    }
public:
    QWidget* readings = new QWidget(this);
    LinkOverlay* overlay = new LinkOverlay(this);
    Monitor() {
        auto layout = new QVBoxLayout(this);
        layout->setContentsMargins(0,0,0,0);
        layout->addWidget(readings);
        blur = new QGraphicsBlurEffect(readings);
        blur->setBlurHints(QGraphicsBlurEffect::QualityHint);
        readings->setGraphicsEffect(blur);
    }
    void setPlayback(bool live) {
        blur->setBlurRadius(12 * devicePixelRatioF());
        blur->setEnabled(!live);
        overlay->setVisible(!live);
    }
};

// Use Qt's handle geometry for painting as well as mouse and keyboard input.
class VolumeSlider final : public QSlider {
public:
    VolumeSlider() : QSlider(Qt::Horizontal) { setCursor(Qt::PointingHandCursor); }
    void paintEvent(QPaintEvent*) override {
        const bool dark = window()->property("night").toBool();
        QStyleOptionSlider opt;
        initStyleOption(&opt);
        auto thumb = QRectF(style()->subControlRect(QStyle::CC_Slider, &opt, QStyle::SC_SliderHandle, this));
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        if (!isEnabled()) p.setOpacity(.45);
        const double y = height() / 2.;
        const double x = thumb.center().x();
        const QColor blue(dark ? "#69cfff" : "#0078ff");
        p.setPen(QPen(dark ? QColor(190,220,255,60) : QColor(38,74,130,47),6,Qt::SolidLine,Qt::RoundCap));
        p.drawLine(QPointF(4,y),QPointF(width()-4,y));
        QLinearGradient level(0,0,width(),0);
        level.setColorAt(0,QColor(dark ? "#709aff" : "#1456ed"));
        level.setColorAt(1,blue);
        if (property("muted").toBool()) {
            level.setColorAt(0,QColor(dark ? "#8394aa" : "#91a7c0"));
            level.setColorAt(1,QColor(dark ? "#a9bdd5" : "#748da9"));
        }
        p.setPen(QPen(level,6,Qt::SolidLine,Qt::RoundCap));
        if (sliderPosition() > minimum())
            p.drawLine(QPointF(opt.upsideDown ? width()-4 : 4,y),QPointF(x,y));
        thumb.setHeight(isSliderDown() ? 24 : underMouse() ? 22 : 20);
        thumb.moveCenter({x,y});
        const double r = thumb.height()/2;
        p.setPen(Qt::NoPen);
        for (int i=2;i>=1;--i) {
            p.setBrush(QColor(6,36,92,13));
            p.drawRoundedRect(thumb.adjusted(-i,1-i,i,i+1),r+i,r+i);
        }
        // Magnify the part of the filled track seen through the thumb.
        p.save();
        QPainterPath bubble;
        bubble.addRoundedRect(thumb,r,r);
        p.setClipPath(bubble);
        if (sliderPosition() > minimum()) {
            const double dx = opt.upsideDown ? 1 : -1;
            p.setPen(QPen(level,isSliderDown() ? 15 : 11,Qt::SolidLine,Qt::RoundCap));
            p.drawLine(QPointF(x+dx*thumb.width()/2,y),QPointF(x,y));
        }
        p.restore();
        QLinearGradient glass(0,thumb.top(),0,thumb.bottom());
        glass.setColorAt(0,QColor(255,255,255,252));
        glass.setColorAt(.5,QColor(244,253,255,isSliderDown() ? 158 : 232));
        glass.setColorAt(1,QColor(228,241,255,228));
        p.setPen(QPen(hasFocus() ? blue : QColor(Qt::white),1));
        p.setBrush(glass);
        p.drawRoundedRect(thumb.adjusted(1,1,-1,-1),r-1,r-1);
    }
};

class Switch final : public QCheckBox {
public:
    explicit Switch(const QString& label) : QCheckBox(label) { setCursor(Qt::PointingHandCursor); }
    void paintEvent(QPaintEvent* event) override {
        QCheckBox::paintEvent(event);
        QStyleOptionButton opt;
        initStyleOption(&opt);
        QRectF track = style()->subElementRect(QStyle::SE_CheckBoxIndicator,&opt,this);
        const bool dark = window()->property("night").toBool();
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.setBrush(isChecked() ? QColor("#1485fa") : QColor(dark ? "#506582" : "#98aecb"));
        p.setPen(hasFocus() ? QPen(palette().text(),1.5) : QPen(Qt::NoPen));
        p.drawRoundedRect(track.adjusted(1,1,-1,-1),11,11);
        p.setPen(Qt::NoPen);
        p.setBrush(Qt::white);
        p.drawEllipse(QPointF(isChecked() ? track.right()-12 : track.left()+12,track.center().y()),9,9);
    }
};

} // namespace glass
