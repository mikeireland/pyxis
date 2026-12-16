#include "spot.hpp"

#include <opencv2/imgproc.hpp>
#include <algorithm>
#include <cmath>
#include <vector>

// Median of every step-th pixel (the exact median of 40000 pixels takes longer than all the rest)
static float quickMedian(const cv::Mat &m, int step, std::vector<float> &buffer) {
    buffer.clear();
    for (int y = 0; y < m.rows; y++) {
        const float *row = m.ptr<float>(y);
        for (int x = (3*y) % step; x < m.cols; x += step) buffer.push_back(row[x]);
    }
    std::nth_element(buffer.begin(), buffer.begin() + buffer.size()/2, buffer.end());
    return buffer[buffer.size()/2];
}

Spot findSpot(const cv::Mat &image, cv::Rect window, const SpotSettings &s) {
    Spot out;
    window &= cv::Rect(0, 0, image.cols, image.rows);
    if (window.width < 20 || window.height < 20) {
        out.why = "window outside the image";
        return out;
    }
    const double smooth = 1.5; // sigma of the smoothing, pixels
    cv::Mat f, level, background, sm;
    image(window).convertTo(f, CV_32F);
    std::vector<float> buffer;

    // Smooth background, from an image 4 times smaller (that is 3 times faster). A bright spot would lift it,
    // so cut the spot off first.
    cv::Mat small;
    cv::resize(f, small, cv::Size(std::max(f.cols/4, 5), std::max(f.rows/4, 5)), 0, 0, cv::INTER_AREA);
    const int b = std::max(s.background_size/4, 1) | 1;
    cv::blur(small, level, cv::Size(b, b));
    cv::Mat diff = cv::abs(small - level);
    const double spread = std::max(1.4826*quickMedian(diff, 1, buffer), 1.0);
    for (int k = 0; k < 2; k++) {
        cv::Mat cut = cv::min(small, level + 3.0*spread);
        cv::blur(cut, level, cv::Size(b, b));
    }
    cv::resize(level, background, f.size(), 0, 0, cv::INTER_LINEAR);
    f -= background;
    cv::GaussianBlur(f, sm, cv::Size(9, 9), smooth);

    const double middle = quickMedian(sm, 7, buffer);
    cv::Mat deviation = cv::abs(sm - middle);
    // All pixels of a dark image can be equal: the spread of a 10-bit step (64) that hardly ever flips
    const double noise = std::max(1.4826*quickMedian(deviation, 7, buffer), 2.0);
    double highest;
    cv::Point p;
    cv::minMaxLoc(sm, nullptr, &highest, nullptr, &p);
    out.peak = highest - middle;
    out.snr = out.peak/noise;
    out.x = p.x + window.x;
    out.y = p.y + window.y;
    if (out.snr < s.snr_min) {
        out.why = "too faint";
        return out;
    }

    // The pixels around the peak that hang together above 30 % of it
    const double threshold = middle + 0.3*out.peak;
    cv::Rect around = cv::Rect(p.x - 25, p.y - 25, 51, 51) & cv::Rect(0, 0, sm.cols, sm.rows);
    cv::Mat mask = sm(around) > threshold, labels;
    cv::connectedComponents(mask, labels, 4, CV_32S);
    const int mine = labels.at<int>(p.y - around.y, p.x - around.x);
    double w = 0, wx = 0, wy = 0, wxx = 0, wyy = 0, wxy = 0;
    for (int y = 0; y < around.height; y++) {
        const int *lab = labels.ptr<int>(y);
        const float *v = sm.ptr<float>(y + around.y) + around.x;
        for (int x = 0; x < around.width; x++) {
            if (lab[x] != mine) continue;
            const double a = v[x] - threshold;
            w += a; wx += a*x; wy += a*y; wxx += a*x*x; wyy += a*y*y; wxy += a*x*y;
        }
    }
    const double mx = wx/w, my = wy/w;
    const double cxx = wxx/w - mx*mx, cyy = wyy/w - my*my, cxy = wxy/w - mx*my;
    out.x = mx + around.x + window.x;
    out.y = my + around.y + window.y;
    // For a Gaussian, the part above 30 % of the peak minus that level has 0.358 of its variance
    const double half = 0.5*(cxx + cyy), root = std::sqrt(0.25*(cxx - cyy)*(cxx - cyy) + cxy*cxy);
    out.sigma = std::sqrt(std::max(half/0.358 - smooth*smooth, 0.0));
    out.elongation = std::sqrt((half + root)/std::max(half - root, 0.05));
    if (out.sigma < s.sigma_min) out.why = "single pixel";
    else if (out.sigma > s.sigma_max) out.why = "too wide";
    else if (out.elongation > s.elongation_max) out.why = "elongated";
    else out.found = true;
    return out;
}
