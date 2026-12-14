#pragma once
#include "glass.h"

namespace glass {
class TrayMenu final : public Surface {
public:
    TrayMenu() : Surface(true) {
        setFixedWidth(284);
        setFocusPolicy(Qt::StrongFocus);
    }
    void showEvent(QShowEvent* e) override {
        Surface::showEvent(e);
        setFocus(Qt::PopupFocusReason);
    }
    void keyPressEvent(QKeyEvent* e) override {
        switch (e->key()) {
        case Qt::Key_Escape: hide(); break;
        case Qt::Key_Up:
        case Qt::Key_Down: {
            const bool next = e->key() == Qt::Key_Down;
            focusNextPrevChild(next);
            if (hasFocus()) focusNextPrevChild(next);
            break;
        }
        case Qt::Key_Enter:
        case Qt::Key_Return:
            if (auto b = qobject_cast<QAbstractButton*>(focusWidget())) b->click();
            break;
        default: Surface::keyPressEvent(e);
        }
    }
};

class MenuRow final : public QPushButton {
    void icon(QPainter& p, const QString& name) const {
        if (name == "quality") {
            for (int i=0; i<3; ++i) {
                const int x = 4+i*6, y = i==1 ? 13 : 7;
                p.drawLine(x,3,x,y-2);
                p.drawLine(x,y+2,x,17);
                p.drawEllipse(QPoint(x,y),2,2);
            }
        } else if (name == "autoConnect") {
            p.drawPolyline(QPolygonF{{6,6},{14,14},{10,18},{10,2},{14,6},{6,14}});
            p.drawArc(QRectF(2,2,16,16),-28*16,56*16);
            p.drawArc(QRectF(2,2,16,16),152*16,56*16);
        } else if (name == "startup") {
            p.drawRoundedRect(QRectF(2,3,16,12),2.5,2.5);
            p.drawLine(7,18,13,18);
            p.drawPolyline(QPolygonF{{7,9},{10,6},{13,9}});
            p.drawLine(10,7,10,12);
        } else if (name == "log") {
            p.drawRoundedRect(QRectF(3.5,2,13,16),2.5,2.5);
            for (int y : {6,10,14}) p.drawLine(7,y,y==14 ? 10 : 13,y);
        } else if (name == "quit") {
            p.drawArc(QRectF(3,3.5,14,14),125*16,290*16);
            p.drawLine(10,2,10,10);
        } else if (name == "driver") {
            p.drawRoundedRect(QRectF(4,4,12,12),3,3);
            p.drawRoundedRect(QRectF(8,8,4,4),1,1);
            for (int i : {7,13}) {
                p.drawLine(i,2,i,4); p.drawLine(i,16,i,18);
                p.drawLine(2,i,4,i); p.drawLine(16,i,18,i);
            }
        } else if (name == "repair") {
            p.drawArc(QRectF(3,3,14,14),40*16,285*16);
            p.drawPolyline(QPolygonF{{11,6},{16,6},{16,1}});
        }
    }
public:
    MenuRow(const QString& name, const QString& label) : QPushButton(label) {
        setCheckable(name=="autoConnect" || name=="startup");
        setProperty("menuRow",true);
        setSizePolicy(QSizePolicy::Expanding,QSizePolicy::Fixed);
        setCursor(Qt::PointingHandCursor);
        setAttribute(Qt::WA_Hover);
    }
    void paintEvent(QPaintEvent*) override {
        const bool dark = window()->property("night").toBool();
        const bool active = underMouse() || isDown() ||
            (hasFocus() && testAttribute(Qt::WA_KeyboardFocusChange));
        const auto name = objectName();
        const QColor ink(dark ? "#eef6ff" : "#10243f");
        const QColor secondary(dark ? "#b6cde9" : "#415c7c");
        const QColor accent(dark ? "#82cbff" : "#0966cd");
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        if (active) {
            QLinearGradient fill(0,0,width(),height());
            fill.setColorAt(0,QColor(isDown() ? "#0052bc" : "#0873e9"));
            fill.setColorAt(1,QColor(isDown() ? "#0364c0" : "#1085ec"));
            p.setPen(QPen(QColor(255,255,255,90),1));
            p.setBrush(fill);
            p.drawRoundedRect(QRectF(rect()).adjusted(.5,.5,-.5,-.5),13,13);
        }
        p.setPen(active ? QColor(Qt::white) : ink);
        if (name=="menuDevice") {
            QFont title("Segoe UI");
            title.setPixelSize(17); title.setWeight(QFont::DemiBold);
            p.setFont(title);
            p.drawText(76,5,width()-118,23,Qt::AlignVCenter,"FreeClip 2");
            auto caption=font();
            caption.setPixelSize(12);
            p.setFont(caption);
            p.setPen(active ? QColor(Qt::white) : secondary);
            p.drawText(89,28,width()-127,21,Qt::AlignVCenter,
                       p.fontMetrics().elidedText(text(),Qt::ElideRight,width()-127));
            p.setPen(Qt::NoPen);
            p.setBrush(property("connected").toBool() ? QColor(dark || active ? "#53edb4" : "#0a946c") : secondary);
            p.drawEllipse(QPointF(80,39),3.5,3.5);
            p.translate(width()-24,28);
            p.setBrush(QColor(255,255,255,dark || active ? 32 : 130));
            p.drawEllipse(QPointF(),13,13);
            p.setPen(QPen(active ? QColor(Qt::white) : accent,1.6,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
            p.drawLine(-4,4,4,-4);
            p.drawPolyline(QPolygonF{{-3,-4},{4,-4},{4,3}});
            return;
        }
        p.drawText(43,0,width()-92,height(),Qt::AlignVCenter,text());
        p.save();
        p.translate(12,8);
        p.setBrush(Qt::NoBrush);
        p.setPen(QPen(active ? QColor(Qt::white) : secondary,1.55,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
        icon(p,name);
        p.restore();
        if (isCheckable()) {
            p.translate(width()-45,8);
            p.setPen(Qt::NoPen);
            p.setBrush(isChecked() ? QColor(active ? "#26c99c" : "#0b82fa") :
                       QColor(dark || active ? "#7488a4" : "#9eb0c7"));
            p.drawRoundedRect(QRectF(0,0,34,20),10,10);
            p.setBrush(Qt::white);
            p.drawEllipse(QPointF(isChecked() ? 24 : 10,10),8,8);
        }
    }
};
} // namespace glass
