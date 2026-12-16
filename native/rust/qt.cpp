// Qt Widgets ABI for the Rust dashboard. Qt parents own child controls.
#include "glass.h"
#include "tray_menu.h"
#include <QtWidgets/QtWidgets>
#include <windows.h>
#include <algorithm>
extern "C" void dashboard_event(int id,int value);
namespace {
class DashboardWindow final: public glass::Wallpaper {
    bool nativeEvent(const QByteArray& type, void* message, qintptr* result) override {
        const auto id = static_cast<MSG*>(message)->message;
        if (id == WM_ENTERSIZEMOVE || id == WM_EXITSIZEMOVE)
            setProperty("inSizeMove", id == WM_ENTERSIZEMOVE);
        return QWidget::nativeEvent(type, message, result);
    }
    void hideEvent(QHideEvent* event) override {
        setProperty("inSizeMove", false);
        QWidget::hideEvent(event);
    }
};
class ChoiceRow final: public QStyledItemDelegate {
    QComboBox* box;
public:
    explicit ChoiceRow(QComboBox* owner): QStyledItemDelegate(owner), box(owner) {}
    QSize sizeHint(const QStyleOptionViewItem& opt,const QModelIndex& index) const override {
        return {opt.fontMetrics.horizontalAdvance(index.data().toString())+48,34};
    }
    void paint(QPainter* p,const QStyleOptionViewItem& opt,const QModelIndex& index) const override {
        const bool dark=box->palette().color(QPalette::Text).lightness()>128;
        const bool checked=index.row()==box->currentIndex();
        const bool hover=opt.state & (QStyle::State_Selected|QStyle::State_MouseOver);
        const QColor accent(dark?"#94caff":"#165db7");
        const QRect r=opt.rect.adjusted(0,1,0,-1);
        p->save();
        p->setRenderHint(QPainter::Antialiasing);
        if(checked || hover){
            p->setPen(Qt::NoPen);
            p->setBrush(checked?QColor(dark?"#304969":"#e7f1ff"):QColor(dark?"#2b394c":"#f1f5fa"));
            p->drawRoundedRect(r,6,6);
        }
        p->setPen(checked?accent:box->palette().color(QPalette::Text));
        p->drawText(r.adjusted(9,0,-26,0),Qt::AlignVCenter|Qt::AlignLeft,index.data().toString());
        if(checked){
            p->translate(r.right()-15,r.center().y());
            p->setPen(QPen(accent,1.7,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
            p->drawPolyline(QPolygonF{{-5,0},{-1.5,3.5},{5,-3.5}});
        }
        p->restore();
    }
};
class ChoiceBox final: public QComboBox {
public:
    ChoiceBox(){
        setMinimumWidth(128);
        setCursor(Qt::PointingHandCursor);
        auto list=new QListView;
        setView(list);
        setItemDelegate(new ChoiceRow(this));
        list->setMouseTracking(true);
        list->setCursor(Qt::PointingHandCursor);
        auto popup=static_cast<QFrame*>(list->window());
        popup->setWindowFlags(Qt::Popup|Qt::FramelessWindowHint|Qt::NoDropShadowWindowHint);
        popup->setAttribute(Qt::WA_TranslucentBackground);
        popup->setFrameShape(QFrame::NoFrame);
    }
    void paintEvent(QPaintEvent* event) override {
        QComboBox::paintEvent(event);
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        p.translate(width()-17,height()/2.);
        if(view()->isVisible())p.rotate(180);
        p.setPen(QPen(palette().color(QPalette::Text),1.5,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
        p.drawPolyline(QPolygonF{{-4,-2},{0,2},{4,-2}});
    }
    void showPopup() override {
        QComboBox::showPopup();
        auto popup=view()->window();
        // The Windows style can add a second, square shadow after polishing.
        popup->setGraphicsEffect(nullptr);
        const auto below=mapToGlobal(QPoint(0,height()));
        const int gap=popup->y()>=below.y()-1?4:-4;
        const auto bounds=screen()->availableGeometry();
        popup->move(popup->x(),qBound(bounds.top(),popup->y()+gap,bounds.bottom()-popup->height()+1));
    }
};
class ClipArt final: public QWidget {
public:
    ClipArt(){setFixedSize(303,144);setAttribute(Qt::WA_TransparentForMouseEvents);}
    void paintEvent(QPaintEvent*) override {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing);
        const auto scale = std::min(width()/218.,height()/119.);
        p.translate((width()-218*scale)/2,(height()-126*scale)/2);
        p.scale(scale,scale);
        struct Clip {double x,y,angle,scale;};
        for(auto [x,y,angle,scale]:{Clip{161,53,32,-0.91},Clip{60,68,-29,1.03}}) {
            p.save();p.translate(x,y);p.rotate(angle);p.scale(scale,std::abs(scale));
            QPainterPath arc(QPointF(11,-29));
            arc.cubicTo(-57,-46,-58,38,9,31);
            for (int i=1;i<=7;++i) {
                p.setPen(QPen(QColor(1,24,63,7),13+i*2));
                p.drawPath(arc.translated(2,6));
            }
            QLinearGradient metal(-39,-30,-15,32);
            metal.setColorAt(0,QColor("#cfeaff"));
            metal.setColorAt(.28,QColor("#2c415f"));
            metal.setColorAt(.63,QColor("#7896c3"));
            metal.setColorAt(.88,QColor("#2a4368"));
            metal.setColorAt(1,QColor("#0f1b34"));
            p.setPen(QPen(QColor("#09152d"),13.5));
            p.drawPath(arc);
            p.setPen(QPen(metal,10.5));
            p.drawPath(arc.translated(0,-1.4));
            p.setPen(QPen(QColor("#9deefbff"),1.4));
            p.drawPath(arc.translated(0,-2.8));
            p.setPen(Qt::NoPen);
            struct Bud {double x,y,w,h,a;};
            for(auto [cx,cy,w,h,rot]:{Bud{7,-29,56,36,21},Bud{8,30,42,41,0}}){
                p.save();p.translate(cx,cy);p.rotate(rot);
                QRectF rect(-w/2,-h/2,w,h);
                for(int i=1;i<=9;++i) {
                    p.setBrush(QColor(2,19,52,6));
                    p.drawRoundedRect(rect.adjusted(2-i,6-i,2+i,6+i),h/2+i,h/2+i);
                }
                QRadialGradient g(0,0,w*.56,-w*.19,-h*.34);
                g.setColorAt(0,QColor("#e7faff"));g.setColorAt(.12,QColor("#91b2da"));
                g.setColorAt(.35,QColor("#446389"));g.setColorAt(.69,QColor("#182d4b"));
                g.setColorAt(.86,QColor("#071121"));g.setColorAt(1,QColor("#3f5982"));
                p.setBrush(g);
                p.setPen(QPen(QColor("#7bdbf7ff"),.65));
                p.drawRoundedRect(rect,h/2,h/2);
                p.setPen(Qt::NoPen);
                QLinearGradient shine(0,-h/2,0,h/2);
                shine.setColorAt(0,QColor("#b0ffffff"));
                shine.setColorAt(.22,QColor("#00ffffff"));
                shine.setColorAt(.82,QColor("#00172342"));
                shine.setColorAt(1,QColor("#aa81caff"));
                p.setBrush(shine);
                p.drawRoundedRect(rect,h/2,h/2);
                p.setBrush(QColor("#baffffff"));
                p.drawEllipse(QRectF(-w*.25,-h*.38,w*.21,1.6));
                p.setBrush(QColor("#030b18"));
                p.setPen(QPen(QColor("#607c9ec3"),.45));
                if(cy>0) {
                    p.rotate(-28);
                    p.drawEllipse(QRectF(2,12,12,4));
                    p.setPen(Qt::NoPen);
                    p.setBrush(QColor("#6382a6"));
                    for(int i=0;i<6;i++) p.drawEllipse(QPointF(4+i*1.5,14),.4,.55);
                } else p.drawRoundedRect(QRectF(10,1,9,2.8),1.4,1.4);
                p.restore();
            }
            p.restore();
        }
    }
};
struct Point {double age,rate;};
class Chart final: public QWidget {
public:
    QVector<Point> points;
    bool live=false,dark=false;
    int last=0;
    Chart(){setMinimumHeight(140);setAccessibleName("最近两分钟的编码码率，单位 kbps");}
    void paintEvent(QPaintEvent*) override {
        QPainter p(this);p.setRenderHint(QPainter::Antialiasing);
        QFont f("Segoe UI");f.setPixelSize(12);p.setFont(f);
        QColor ink(dark?"#bcd4ec":"#425979"),grid(dark?"#495f7e":"#c1d3ec");
        QColor blue(dark?"#62d6ff":"#006aff"),amber(dark?"#ffc480":"#bc5c0e");
        const double right=width()-23,bottom=height()-28;
        auto x=[&](double age){return right-age*(right-42)/120;};
        const bool show320=last==320 || std::any_of(points.cbegin(),points.cend(),
            [](const Point& point){return point.rate==320;});
        auto y=[&](double rate){return 13+(960-rate)*(bottom-23)/(show320?640:320);};
        for(int rate:{960,640,320}){
            if(rate==320 && !show320) break;
            p.setPen(ink);p.drawText(QPointF(2,y(rate)+4),QString::number(rate));
            p.setPen(QPen(grid,1,Qt::DashLine));p.drawLine(QPointF(42,y(rate)),QPointF(right,y(rate)));
        }
        for(int sec=120;sec>=0;sec-=30){
            p.setPen(ink);p.drawText(QRectF(x(sec)-22,bottom+6,44,20),Qt::AlignCenter,
                sec?QString("−%1s").arg(sec):QString("现在"));
        }
        if(points.empty()) return;
        for(int i=0;i<points.size();++i){
            auto pt=points[i];
            auto next=i+1<points.size()?&points[i+1]:nullptr;
            double end=next?next->age:(live?0:pt.age);
            if(pt.age-end>=3)continue;
            double a=x(pt.age),b=x(end),top=y(pt.rate);
            QColor col=pt.rate==960?blue:amber;
            QLinearGradient fill(0,top,0,bottom);
            auto tint=col;tint.setAlpha(44);fill.setColorAt(0,tint);tint.setAlpha(3);fill.setColorAt(1,tint);
            p.fillRect(QRectF(a,top,b-a,bottom-top),fill);
            p.setPen(QPen(col,2.6));p.drawLine(QPointF(a,top),QPointF(b,top));
            if(next && next->rate!=pt.rate)p.drawLine(QPointF(b,top),QPointF(b,y(next->rate)));
        }
        if(live){
            const QPointF tip(right,y(last));
            QColor color=last==960?blue:amber;
            p.setPen(Qt::NoPen);
            auto halo=color;halo.setAlpha(45);
            p.setBrush(halo);p.drawEllipse(tip,9,9);
            p.setPen(QPen(Qt::white,1.7));
            p.setBrush(color);p.drawEllipse(tip,5,5);
        }
    }
};
// Rasterize scalable symbols at the window's current monitor scale.
template<typename Draw>
QPixmap symbol(QWidget* w, int width, int height, Draw draw) {
    const auto dpi=w->devicePixelRatioF();
    QPixmap pix(qRound(width*dpi),qRound(height*dpi));
    pix.setDevicePixelRatio(dpi);
    pix.fill(Qt::transparent);
    QPainter p(&pix);
    p.setRenderHint(QPainter::Antialiasing);
    draw(p);
    return pix;
}
QApplication *app;
QIcon logo;
}
extern "C" {
void qt_init(const char* icon){
    static int argc=1;static char arg[]="WinClip";static char* argv[]={arg,nullptr};
    app=new QApplication(argc,argv);app->setQuitOnLastWindowClosed(false);
    app->setApplicationDisplayName("WinClip");
    logo=QIcon(QString::fromUtf8(icon));
    app->setWindowIcon(logo);
}
void qt_destroy(){logo=QIcon();delete app;app=nullptr;}
int qt_exec(){return app->exec();}
void qt_quit(){app->quit();}
bool qt_dark(){return app->styleHints()->colorScheme()==Qt::ColorScheme::Dark;}
QWidget* qt_widget(int type,const char* name,const char* text,int event){
    QWidget* w=nullptr;QString s=QString::fromUtf8(text);
    switch(type){
    case 0:w=new QWidget;break;
    case 1:w=QString::fromUtf8(name)=="divider" ? new QFrame : new glass::Surface;break;
    case 2:w=new QLabel(s);break;
    case 3:{
        auto b=new QPushButton(s);w=b;b->setCursor(Qt::PointingHandCursor);
        QObject::connect(b,&QPushButton::clicked,[event]{dashboard_event(event,0);});break;}
    case 4:w=new QStackedWidget;break;
    case 5:w=new ClipArt;break;
    case 6:w=new Chart;break;
    case 7:{
        auto b=new glass::VolumeSlider;w=b;b->setFixedHeight(28);b->setRange(0,100);
        b->setAccessibleName(s);
        QObject::connect(b,&QSlider::valueChanged,[event](int v){dashboard_event(event,v);});break;}
    case 8:{
        auto b=new ChoiceBox;w=b;b->setAccessibleName(s);
        QObject::connect(b,&QComboBox::currentIndexChanged,[event](int v){dashboard_event(event,v);});break;}
    case 9:{
        auto b=new glass::Switch(s);w=b;
        // UI Automation can toggle a checkbox without a click. qt_set
        // blocks signals when refreshing the UI from saved preferences.
        QObject::connect(b,&QCheckBox::toggled,[event](bool v){dashboard_event(event,v);});break;}
    case 10:{auto b=new QLabel;w=b;b->setPixmap(logo.pixmap(40,40));break;}
    case 11:w=new DashboardWindow;w->setWindowTitle(s);w->setWindowIcon(logo);break;
    case 12:w=new glass::Surface(true);w->setWindowTitle(s);break;
    case 13:{auto b=new QLabel(s);w=b;b->setMinimumWidth(44);b->setAlignment(Qt::AlignRight|Qt::AlignVCenter);break;}
    case 14:{auto b=new QLabel(s);w=b;b->setWordWrap(true);break;}
    case 15:w=new ClipArt;w->setFixedSize(64,48);break;
    case 16:{auto b=new QPushButton;w=b;b->setFixedSize(34,34);b->setCursor(Qt::PointingHandCursor);
        QObject::connect(b,&QPushButton::clicked,[event]{dashboard_event(event,0);});break;}
    case 17:{
        auto row=new glass::MenuRow(QString::fromUtf8(name),s);
        w=row;
        if(QString::fromUtf8(name)=="menuDevice"){
            auto art=new ClipArt;
            art->setParent(row);
            art->move(9,8);
            art->setFixedSize(58,40);
            row->setToolTip("打开主界面");
        }
        QObject::connect(row,&QPushButton::clicked,[row,event](bool checked){
            if(!row->isCheckable()) row->window()->hide();
            dashboard_event(event,checked);
        });
        break;}
    case 18:w=new glass::TrayMenu;w->setWindowTitle(s);break;
    case 19:w=new glass::Monitor;break;
    }
    w->setObjectName(QString::fromUtf8(name));return w;
}
QBoxLayout* qt_box(QWidget* owner,bool vertical,int gap,int l,int t,int r,int b){
    if(auto monitor=dynamic_cast<glass::Monitor*>(owner)) owner=monitor->readings;
    auto box=new QBoxLayout(vertical?QBoxLayout::TopToBottom:QBoxLayout::LeftToRight,owner);
    box->setContentsMargins(l,t,r,b);box->setSpacing(gap);return box;
}
void qt_add(QBoxLayout* parent,QWidget* w,int stretch,int align){
    parent->addWidget(w,stretch,align<0?Qt::AlignLeft:align>0?Qt::AlignRight:Qt::Alignment{});
}
void qt_layout(QBoxLayout* parent,QBoxLayout* child,int stretch){
    if(child)parent->addLayout(child,stretch);
    else if(stretch>0)parent->addSpacing(stretch);else parent->addStretch();
}
void qt_page(QStackedWidget* stack,QWidget* page){stack->addWidget(page);}
void qt_menu_model(QWidget* w,const char* model){
    const auto title=QString::fromUtf8(model);
    if(w->property("model").toString()==title) return;
    w->setProperty("model",title);
    w->setAccessibleName(title+" · 打开主界面");
    w->update();
}
void qt_text(QWidget* w,const char* s){
    const auto text=QString::fromUtf8(s);
    if(w->objectName()=="sound"){
        w->setAccessibleName(text);w->setToolTip(text);
    }else w->setProperty("text",text);
}
void qt_controls(QWidget* w,bool dark,bool connected,int power,bool muted,int volume,bool paused,bool ready){
    const QColor blue(dark?"#94caff":"#2468ca");
    const QColor ink(dark?"#becde1":"#455d78");
    const QColor green(dark?"#53dcb0":"#16926e");
    const bool quick = w->objectName()=="quick";
    auto sound=w->findChild<QPushButton*>("sound");
    sound->setIconSize(QSize(20,20));
    sound->setIcon(QIcon(symbol(w,20,20,[&](QPainter& p){
        p.setPen(QPen(blue,1.6,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
        p.drawPolygon(QPolygonF{{2,7.5},{5,7.5},{9,4},{9,16},{5,12.5},{2,12.5}});
        if(muted || !volume){
            p.drawLine(13,8,17,12);p.drawLine(17,8,13,12);
        }else{
            QPainterPath waves;
            waves.moveTo(12,7);waves.cubicTo(14,8.5,14,11.5,12,13);
            if(volume>=50){waves.moveTo(15,4.5);waves.cubicTo(18.5,7.5,18.5,12.5,15,15.5);}
            p.drawPath(waves);
        }
    })));
    if (w->objectName()=="trayMenu") {
        auto slider=w->findChild<QSlider*>();
        if(slider->property("muted").toBool()!=muted){
            slider->setProperty("muted",muted);
            slider->update();
        }
        return;
    }
    auto status=w->findChild<QLabel*>("dot");
    status->setPixmap(symbol(w,8,8,[&](QPainter& p){
        p.setPen(Qt::NoPen);p.setBrush(connected?green:ink);p.drawEllipse(QRectF(.5,.5,7,7));
    }));
    auto battery=w->findChild<QLabel*>("batteryIcon");
    battery->setPixmap(symbol(w,24,16,[&](QPainter& p){
        p.setPen(QPen(ink,1.25));p.drawRoundedRect(QRectF(1,2.5,19,11),2.5,2.5);
        p.setPen(Qt::NoPen);p.setBrush(ink);p.drawRoundedRect(QRectF(21.5,6,1.5,4),.75,.75);
        if(power>0){
            p.setBrush(power<=15?QColor("#ef884a"):green);
            p.drawRoundedRect(QRectF(3,4.5,15*power/100.,7),1,1);
        }
    }));
    auto toggle=w->findChild<QPushButton*>(quick ? "toggle" : "connect");
    // Leave a little space between the outer strokes and the first character.
    toggle->setIconSize(QSize(20,16));
    if (!ready) toggle->setIcon(QIcon());
    else toggle->setIcon(QIcon(symbol(w,20,16,[&](QPainter& p){
        p.translate(8,8);
        glass::chain(p, quick ? ink : QColor(Qt::white), paused);
    })));
    if (!quick) {
        auto nav = w->findChild<QPushButton*>("flat");
        nav->setIcon(QIcon(symbol(w,18,18,[&](QPainter& p){
            p.setPen(QPen(nav->palette().color(QPalette::ButtonText),1.55,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
            if(w->findChild<QStackedWidget*>()->currentIndex()==1){
                p.drawPolyline(QPolygonF{{11,3},{5,9},{11,15}});
            } else {
                for(int y:{5,13}){
                    int x = y==5 ? 11 : 6;
                    p.drawLine(2,y,x-2,y);
                    p.drawLine(x+2,y,16,y);
                    p.drawEllipse(QPoint(x,y),2,2);
                }
            }
        })));
        auto wave=w->findChild<QLabel*>("wave");
        wave->setPixmap(symbol(w,20,20,[&](QPainter& p){
            p.setPen(QPen(blue,2.1,Qt::SolidLine,Qt::RoundCap));
            for(int x=2;x<=18;x+=4){
                int h=x==10?8:(x==6?4:(x==14?5:1));
                p.drawLine(x,10-h,x,10+h);
            }
        }));
        return;
    }
    auto open=w->findChild<QPushButton*>("open");
    open->setLayoutDirection(Qt::RightToLeft);
    open->setIcon(QIcon(symbol(w,16,16,[&](QPainter& p){
        p.setPen(QPen(blue,1.6,Qt::SolidLine,Qt::RoundCap,Qt::RoundJoin));
        p.drawPolyline(QPolygonF{{6,3.5},{10.5,8},{6,12.5}});
    })));
}
void qt_style(QWidget* w,const char* s){w->setStyleSheet(QString::fromUtf8(s));}
void qt_options(QComboBox* w,const char* entries,int index){
    QSignalBlocker block(w);w->clear();w->addItems(QString::fromUtf8(entries).split('|'));w->setCurrentIndex(index);
}
void qt_set(QWidget* w,const char* key,int value){
    QSignalBlocker block(w);w->setProperty(key,value);
    if (qobject_cast<QStackedWidget*>(w)) w->window()->update();
}
int qt_get(QWidget* w,const char* key){return w->property(key).toInt();}
void qt_monitor(glass::Monitor* monitor,bool live){
    monitor->setPlayback(live);
}
bool qt_test_monitor(glass::Monitor* monitor,bool live){
    auto overlay=monitor->overlay;
    return monitor->readings->graphicsEffect()->isEnabled()!=live &&
           overlay->isVisible()!=live && overlay->geometry()==monitor->rect() &&
           overlay->testAttribute(Qt::WA_TransparentForMouseEvents) &&
           overlay->focusPolicy()==Qt::NoFocus && !monitor->findChild<QAbstractButton*>();
}
void qt_chart(Chart* chart,const Point* points,int count,int rate,bool live,bool dark){
    chart->points.clear();
    for(int i=0;i<count;++i) chart->points.append(points[i]);
    chart->last=rate;chart->live=live;chart->dark=dark;chart->update();
}
void qt_fixed_size(QWidget* w,int width,int height){
    w->setWindowFlag(Qt::WindowMaximizeButtonHint, false);
    w->setWindowFlag(Qt::MSWindowsFixedSizeDialogHint);
    w->setFixedSize(width,height);
}
void qt_show(QWidget* w,int mode){
    if(mode==0){w->hide();return;}
    if(mode==1){
        w->showNormal();
        if(!w->testAttribute(Qt::WA_DontShowOnScreen) && !IsWindowVisible((HWND)w->winId())) ShowWindow((HWND)w->winId(),SW_SHOW);
        w->raise();w->activateWindow();return;
    }
    auto pos=QCursor::pos();auto screen=app->screenAt(pos);
    auto rect=(screen?screen:app->primaryScreen())->availableGeometry();
    w->adjustSize();
    w->move(qMax(rect.left(),qMin(pos.x()-w->width()/2,rect.right()-w->width()-8)),
            qMax(rect.top(),qMin(pos.y()-w->height()-10,rect.bottom()-w->height()-8)));
    w->show();
}
void qt_delete(QWidget* w){delete w;}
void qt_hidden(QWidget* w){w->setAttribute(Qt::WA_DontShowOnScreen);}
void qt_test_drag(QWidget* w,bool start){
    SendMessageW((HWND)w->winId(),start?WM_ENTERSIZEMOVE:WM_EXITSIZEMOVE,0,0);
}
bool qt_capture(QWidget* w,const char* path){
    app->processEvents();
    auto image = w->grab().toImage();
    // The Python reference uses a different material. Compare the actual
    // content of visible controls independently of font and layout changes.
    QStringList content;
    for (auto child : w->findChildren<QWidget*>()) {
        if (!child->isVisibleTo(w)) continue;
        QString text;
        if (auto label = qobject_cast<QLabel*>(child))
            text = QTextDocumentFragment::fromHtml(label->text()).toPlainText();
        else if (auto button = qobject_cast<QAbstractButton*>(child))
            text = button->text().isEmpty() ? button->accessibleName() : button->text();
        else if (auto box = qobject_cast<QComboBox*>(child))
            text = box->currentText();
        if (!text.isEmpty()) content.append(text.simplified());
    }
    image.setText("controls",content.join("\n"));
    return image.save(QString::fromUtf8(path));
}
bool qt_test_glass(QWidget* w){
    auto surface = w->findChild<QFrame*>("hero");
    if (!surface) surface = qobject_cast<QFrame*>(w);
    auto slider = surface->findChild<QSlider*>();
    const auto original = surface->grab().toImage();
    const QPointF point(surface->width()/2., 4);
    QHoverEvent hover(QEvent::HoverMove,point,surface->mapToGlobal(point),QPointF(-1,-1));
    QApplication::sendEvent(surface,&hover);
    const bool changed = original != surface->grab().toImage();
    QHoverEvent leave(QEvent::HoverLeave,QPointF(-1,-1),QPointF(-1,-1),point);
    QApplication::sendEvent(surface,&leave);
    if (!changed || original != surface->grab().toImage()) return false;
    const auto track = slider->grab().toImage();
    slider->setSliderDown(true);
    const bool pressed = track != slider->grab().toImage();
    slider->setSliderDown(false);
    return pressed && track == slider->grab().toImage();
}
// The hidden render test has no live dashboard event receiver.
bool qt_test_menu(QWidget* w){
    auto mute=w->findChild<QPushButton*>("sound");
    auto slider=w->findChild<QSlider*>();
    auto startup=w->findChild<QPushButton*>("startup");
    auto header=w->findChild<QPushButton*>("menuDevice");
    if (!mute || !slider || !startup || !header || w->findChild<QLabel*>("level")) return false;
    if (!mute->text().isEmpty() || mute->accessibleName()!="静音") return false;
    mute->click();
    slider->setValue(42);
    if (!w->isVisible() || slider->value()!=42) return false;
    auto key=[](QWidget* target,int code){
        QKeyEvent press(QEvent::KeyPress,code,Qt::NoModifier);
        QApplication::sendEvent(target,&press);
    };
    key(w,Qt::Key_Down);
    if (w->focusWidget()!=header) return false;
    startup->click();
    if (!w->isVisible() || !startup->isChecked()) return false;
    key(startup,Qt::Key_Escape);
    if (w->isVisible()) return false;
    w->show();
    header->click();
    if (w->isVisible()) return false;
    w->show();
    const QPointF outside(-20,-20);
    QMouseEvent press(QEvent::MouseButtonPress,outside,w->mapToGlobal(outside),
                      Qt::LeftButton,Qt::LeftButton,Qt::NoModifier);
    QApplication::sendEvent(w,&press);
    return !w->isVisible();
}
bool qt_capture_choices(QComboBox* box,const char* path){
    auto popup=box->view()->window();
    popup->setAttribute(Qt::WA_DontShowOnScreen);
    box->showPopup();
    app->processEvents();
    const auto image=popup->grab().toImage();
    bool ok=image.save(QString::fromUtf8(path)) && box->view()->verticalScrollBar()->maximum()==0;
    for(int x:{0,image.width()-1})
        for(int y:{0,image.height()-1})
            ok=ok && image.pixelColor(x,y).alpha()==0;
    box->hidePopup();
    return ok;
}
}
