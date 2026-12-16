#pragma once

#include <opencv2/core.hpp>
#include <string>

/*
Is there a star in this part of the image, and where? (2026-12-16)

centroid.hpp always returns a position, also without a star: then it is the brightest bit of noise. A
servo that follows it chases the noise. findSpot looks for one compact spot that stands out of the
noise and says no otherwise. The same idea as servers/fi_search/star_detect.py, on the raw 16-bit image
and fast enough for every frame of the tip/tilt servo.
*/
struct SpotSettings {
    double snr_min = 8.0;       // height of the (smoothed) spot over the noise
    double sigma_min = 0.7;     // pixels; a hot pixel is smaller
    double sigma_max = 7.0;     // pixels; a glow is larger
    double elongation_max = 2.5;// the edge of a glow is a ridge
    int background_size = 41;   // pixels; light that is smooth over this size is taken out
};

struct Spot {
    bool found = false;
    double x = 0, y = 0;        // pixels in the image (of the best candidate, also if not found)
    double snr = 0;
    double peak = 0;            // of the smoothed spot over the background, in units of the image
    double sigma = 0;           // pixels
    double elongation = 0;
    std::string why;            // why not found
};

// image: CV_16U; window: where to look (clipped to the image)
Spot findSpot(const cv::Mat &image, cv::Rect window, const SpotSettings &settings = SpotSettings());
