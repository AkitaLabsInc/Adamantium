// SPDX-License-Identifier: BSD-2-Clause
// Rebuild the original scenes in the appearance/ directory with
// c++ -O3 -std=c++17 [-fopenmp] wallpapers.cc -ljpeg -o render && ./render
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>
#include <jpeglib.h>

namespace {
using namespace std;
struct RGB {
    double r, g, b;
    RGB operator+(RGB c) const { return {r+c.r, g+c.g, b+c.b}; }
    RGB operator*(double v) const { return {r*v, g*v, b*v}; }
};

RGB color(int c) { return {double(c>>16), double((c>>8)&255), double(c&255)}; }
double sat(double t) { return clamp(t, 0., 1.); }
double sq(double t) { return t*t; }
double glow(double t) { return exp(-sq(t)); }
double smooth(double t) { t=sat(t); return t*t*(3-2*t); }
RGB mix(RGB a, RGB b, double t) { t=sat(t); return a*(1-t)+b*t; }
RGB ramp(int a, int b, double t) { return mix(color(a),color(b),t); }

double randomAt(int x, int y) {
    uint32_t v = x*0x9e3779b1u + y*0x6d2b79f5u;
    v = (v^(v>>16))*0x7feb352du;
    v = (v^(v>>15))*0x846ca68bu;
    return (v^(v>>16))/4294967296.;
}

double noise(double x, int seed) {
    int i = int(floor(x));
    double a = randomAt(i,seed);
    return a+(randomAt(i+1,seed)-a)*smooth(x-i);
}

double stars(double u, double v) {
    double x = u*71, y = v*71;
    int i=int(floor(x)), j=int(floor(y));
    double s = randomAt(i,j);
    if (s < .87) return 0;
    double d = sq(x-i-.2-.6*randomAt(i+101,j))+sq(y-j-.2-.6*randomAt(i,j+110));
    return sq((s-.87)/.13)*(exp(-d*630)+.16*exp(-d*70));
}

RGB ember(double x, double y) {
    RGB c = ramp(0x090c15,0x39212a,glow((x-.83)*2)*glow((y-.34)*2));
    // Each crest has a narrow specular edge and a wider roll-off on the far side.
    for (int i=0;i<7;i++) {
        double u=x-.52, t=i/6.;
        double ridge=.395+.42*t-(.29+.24*t)*sin(4.9*u-1.25*t+.37)
            -.19*u+.10*cos(7*u-3*t)-.30*t*t;
        double d=y-ridge, w=.082+.10*sq(sin(x*4+1.4*t));
        double sun=.16+.84*glow((x-.73+.53*t)*3.45);
        double edge=glow(d/.0022)+.48*glow(d/.018);
        RGB base=ramp(0x110f1c,0x5b2230,glow((x-.72)*3));
        RGB silk=mix(base,ramp(0x974132,0xff935b,sun),exp(-abs(d)/w)*sun);
        silk=silk+color(0xff793d)*(sun*edge*.64)+color(0xfcafa4)*(.24*glow((d-.06)/.072)*sun);
        c=mix(c,silk,smooth(.5+800*d))+color(0xff5e24)*(.13*sun*exp(-abs(d)/.036));
    }
    return c*(1-.59*smooth((y-.59)/.47));
}

RGB pearl(double x, double y) {
    double u=x+.42*y, v=y-.26*x;
    RGB c=ramp(0xe7edf6,0xb9c9de,x+y*.4);
    for (int i=0;i<6;i++) {
        double d=u-.17-i*.19+.19*cos(3.7*v+i*.52)+.48*v;
        double f=.08+.25*sq(sin(v*3+i*.9));
        RGB cool=ramp(0x92a6c4,0xe8f0f9,.4+.6*cos(4*v+i));
        RGB paper=mix(cool,color(0xffffff),exp(-abs(d)/f));
        paper=mix(paper,color(0xf8decc),.65*glow((v-.08*i+.12)*4)*glow((d-.12)*6));
        c=mix(c*(1-.13*exp(-abs(d)/.049)),paper,smooth(.5+800*d));
    }
    return c;
}

RGB dune(double x, double y) {
    double r=hypot(1.7778*(x-.692),y-.307);
    RGB c=ramp(0xeca47a,0xffe8c6,smooth(y*1.7))+color(0xffddaa)*(.17*glow(r/.24));
    c=mix(c,color(0xfff8d7),smooth((.077-r)*950));
    for (int i=0;i<7;i++) {
        double t=i/6., a=x*(i%2 ? -1 : 1);
        double u=a+.36*sin(i*8.7), k=.12+.20*t;
        double h=.445+.461*t+k*(.53*sin(4.3*u+.4*i)+.22*sin(8*u-i*.21));
        double d=y-h, f=smooth(.5+.65*cos(5*u+i*.42+3*d));
        RGB sand=mix(ramp(0xe49863,0x8b3441,t),ramp(0xffd695,0xed7145,t),f);
        sand=mix(sand,ramp(0xc45b44,0x411c32,t),1-exp(-abs(d)/(.116+.071*f)));
        sand=sand+color(0xffb86d)*(.14*exp(-abs(d)/.011)*f);
        c=mix(c,sand,smooth(.5+d*960));
    }
    return c;
}

RGB aurora(double x, double y) {
    // Ripple the sampling position on the water, leaving the sky continuous.
    double wave=noise(y*1460,31)-.5;
    bool lake=y>.765;
    double v=lake ? 1.53-y+.16*(y-.765)*wave : y;
    RGB c=ramp(0x060d23,0x27798c,sq(v*1.45))+color(0xbadfff)*stars(x*1.78,v);
    for (int i=0;i<3;i++) {
        double u=x+.085*v+.08*sin(2.8*x+.7*i+v);
        double d=.215+.12*i+.117*sin(6*u+i*2.2)+.063*sin(12*u+1.2*i)-v;
        double ray=.44+.27*noise(u*93,i)+.16*noise(u*351,i)+.13*noise(u*914,i);
        double veil=exp(-abs(d)/(d>0?.126:.027))*(.32+.66*sq(sin(u*5+i)));
        c=c+color(i==0?0x784de0:i==1?0x28ffab:0x24bfce)*(veil*ray);
    }
    for (int i=0;i<4;i++) {
        double h=.435+i*.077+.103*glow((x-.47)*4.2);
        for (double s=9;s<3200;s*=2.1)
            h+=(noise(s*x,17+i)-.5)*.84/s;
        if (i>1) h-=.012*noise(x*1400,i);
        h=min(h,.727-i*.002);
        c=mix(c,ramp(0x030d19,0x24405b,exp(-i*.9)*exp(-abs(h-v)*10)),
              smooth(.5+(v-h)*900));
    }
    if (lake) c=c*(.63+.23*wave)+color(0x2bb3ac)*((.14+.08*wave)*glow((x-.49)*6));
    return c;
}

RGB halo(double x, double y) {
    double u=1.7778*(x-.60), v=y-.96;
    double r=hypot(u,v)-.70, az=atan2(u,-v);
    double rim=.13+.87*glow((az+.32)*2.44);
    RGB neon=ramp(0x6451ff,0x43d7ff,smooth(-az+.12));
    RGB c=ramp(0x050718,0x36206e,glow((az-.14)*2.)*glow(r*3.3));
    c=c+color(0xcaddff)*stars(x*1.78,y);
    RGB body=ramp(0x06071a,0x22225b,glow((az-.33)*1.64)*exp(-abs(r)*3.4));
    c=mix(body,c,smooth(.5+r*940));
    c=c+neon*(rim*(.71*exp(-abs(r)*13)+1.13*exp(-abs(r)*133)))
        +color(0xffffff)*(rim*glow(r/.0019));
    double a=.963*u-.27*v, b=.27*u+.963*v;
    double arc=hypot(.29*a,b+.32);
    double f=.05+.86*glow((a-.52)*4)+.31*glow((a+.77)*7);
    for (double radius : {.268,.292,.295,.342})
        c=c+ramp(0x9163ff,0xfecbff,f)*((.79*glow((arc-radius)*1050)+
            .13*glow((arc-radius)*98))*f);
    return c;
}

// Overlapping black metal fins catch a long, narrow studio light.
RGB onyx(double x, double y) {
    RGB c=ramp(0x010102,0x242529,glow(3.1*(x-.67))*glow(3*(y-.18)));
    for (int i=0;i<5;i++) {
        double t=i/4., u=x-.57;
        double edge=.35+.41*t-(.84-.23*t)*u-.19*sin(5.7*u-.52-2.1*t)
                    +.34*u*u;
        double d=y-edge, r=abs(d);
        double key=.92*glow((u-.15+.39*t)*5.6)+.27*glow((u+.29-.65*t)*8);
        double shine=key*(.70*glow(r/.0016)+.22*exp(-r/.008));
        double roll=(.030+.28*key)*exp(-r/(.046+.014*t));
        double bounce=.065*key*glow((r-.09)/.06);
        RGB metal=color(0x040405)+color(0xe1e3ea)*(roll+bounce);
        c=mix(c*(1-.91*exp(-r/.033)),metal,smooth(.5+960*d));
        c=c+color(0xf5f6fa)*(shine+.08*key*exp(-r/.018));
    }
    return c*(1-.72*smooth((y-.64)/.42));
}

RGB bloom(double x, double y) {
    double u=(x-.64)*1.7778, v=(y-.65);
    RGB c=ramp(0xf6dfef,0xb8baf4,x-y*.7);
    for (int i=0;i<10;i++) {
        double a=i*.67-2, s=1.22-.106*i;
        double l=(u*cos(a)-v*sin(a))/s, b=(u*sin(a)+v*cos(a))/s;
        double d=.46-hypot((l-.43)*.69,b+.183*sin(3*l+.4));
        double edge=exp(-abs(d)*24);
        RGB tint=ramp(0x8854ae,0xfa859f,.5+.5*cos(3*l+i*2.24));
        RGB petal=mix(tint,ramp(0xffd6b9,0xffedfc,smooth(2*l)),.93*smooth(l+.19));
        petal=petal+color(0xffdfed)*(.32*edge+.074*glow((b+.16)*8));
        c=mix(c*(1-.115*exp(-abs(d)*12)),petal,smooth(.5+d*580*s));
    }
    return c;
}
}

int main(int argc, char **argv) {
    int w=argc==2 ? atoi(argv[1]) : 3840;
    if (w<160 || w>7680 || w%16) return 64;
    int h=w*9/16;
    struct Scene { const char *name; RGB (*paint)(double,double); };
    const Scene scenes[]={{"Ember",ember},{"Pearl",pearl},{"Dune",dune},
        {"Aurora",aurora},{"Halo",halo},{"Bloom",bloom},{"Onyx",onyx}};
    vector<unsigned char> buf(w*h*3);
    for (auto scene: scenes) {
        #pragma omp parallel for
        for (int j=0;j<h;j++) {
            for (int i=0;i<w;i++) {
                RGB c=scene.paint((i+.5)/w,(j+.5)/h);
                double grain=(randomAt(i,j)+randomAt(i+113,j)-1)*3.2+.5;
                auto p=&buf[(j*w+i)*3];
                for (double value : {c.r,c.g,c.b})
                    *p++=clamp(value+grain,0.,255.);
            }
        }
        char file[128];
        snprintf(file,sizeof(file),"Adamantium%s-%dx%d.jpg",scene.name,w,h);
        FILE *out=fopen(file,"wb");
        if (!out) return 1;
        jpeg_compress_struct jpeg{};
        jpeg_error_mgr errors;
        jpeg.err=jpeg_std_error(&errors);
        jpeg_create_compress(&jpeg);
        jpeg_stdio_dest(&jpeg,out);
        jpeg.image_width=w;
        jpeg.image_height=h;
        jpeg.input_components=3;
        jpeg.in_color_space=JCS_RGB;
        jpeg_set_defaults(&jpeg);
        jpeg_set_quality(&jpeg,94,TRUE);
        jpeg_start_compress(&jpeg,TRUE);
        while (jpeg.next_scanline<jpeg.image_height) {
            auto row=&buf[jpeg.next_scanline*w*3];
            jpeg_write_scanlines(&jpeg,&row,1);
        }
        jpeg_finish_compress(&jpeg);
        jpeg_destroy_compress(&jpeg);
        if (fclose(out)) return 1;
    }
}
