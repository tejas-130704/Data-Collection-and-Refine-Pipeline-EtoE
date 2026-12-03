#include <iostream>
#include <ins_realtime_stitcher.h>
#include <ins_stitcher.h>
#include <camera/camera.h>
#include <camera/device_discovery.h>

#include <iostream>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <chrono>
#include <vector>
#include <sstream>
#include <algorithm>
#include <cctype>
#include <cerrno>

#ifdef _WIN32
#include <io.h>
#include <direct.h>
#else
#include <dirent.h>
#include <sys/stat.h>
#include <unistd.h>
#endif
#include <opencv2/opencv.hpp>

const std::string window_name = "realtime_stitcher";

std::vector<std::string> split(const std::string& s, char delimiter) {
    std::vector<std::string> tokens;
    std::string token;
    std::istringstream tokenStream(s);

    while (std::getline(tokenStream, token, delimiter)) {
        tokens.push_back(token);
    }

    return tokens;
}

std::string toLowerCopy(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

bool isInsvFile(const std::string& path) {
    const auto lower = toLowerCopy(path);
    if (lower.size() < 5) {
        return false;
    }
    return lower.substr(lower.size() - 5) == ".insv";
}

bool isRegularFile(const std::string& path) {
#ifdef _WIN32
    struct _stat info {};
    if (_stat(path.c_str(), &info) != 0) {
        return false;
    }
    return (info.st_mode & _S_IFREG) != 0;
#else
    struct stat info {};
    if (stat(path.c_str(), &info) != 0) {
        return false;
    }
    return S_ISREG(info.st_mode);
#endif
}

bool isDirectory(const std::string& path) {
#ifdef _WIN32
    struct _stat info {};
    if (_stat(path.c_str(), &info) != 0) {
        return false;
    }
    return (info.st_mode & _S_IFDIR) != 0;
#else
    struct stat info {};
    if (stat(path.c_str(), &info) != 0) {
        return false;
    }
    return S_ISDIR(info.st_mode);
#endif
}

std::string joinPath(const std::string& base, const std::string& name) {
    if (base.empty()) {
        return name;
    }
    const char last = base.back();
    if (last == '/' || last == '\\') {
        return base + name;
    }
    return base + "/" + name;
}

std::string getStem(const std::string& path) {
    const size_t slash_pos = path.find_last_of("/\\");
    std::string filename = (slash_pos == std::string::npos) ? path : path.substr(slash_pos + 1);
    const size_t dot_pos = filename.find_last_of('.');
    if (dot_pos == std::string::npos) {
        return filename;
    }
    return filename.substr(0, dot_pos);
}

std::string getCurrentWorkingDir() {
    char buffer[4096];
#ifdef _WIN32
    if (_getcwd(buffer, sizeof(buffer)) != nullptr) {
        return std::string(buffer);
    }
#else
    if (getcwd(buffer, sizeof(buffer)) != nullptr) {
        return std::string(buffer);
    }
#endif
    return ".";
}

bool createDirectories(const std::string& path) {
    if (path.empty()) {
        return false;
    }
    std::string normalized = path;
    std::replace(normalized.begin(), normalized.end(), '\\', '/');
    std::string current;
    size_t start = 0;
    if (!normalized.empty() && normalized[0] == '/') {
        current = "/";
        start = 1;
    }
    while (start < normalized.size()) {
        size_t end = normalized.find('/', start);
        std::string part = normalized.substr(start, end - start);
        if (!part.empty()) {
            if (current.empty() || current == "/") {
                current += part;
            }
            else {
                current += "/" + part;
            }
#ifdef _WIN32
            if (_mkdir(current.c_str()) != 0 && errno != EEXIST) {
                return false;
            }
#else
            if (mkdir(current.c_str(), 0755) != 0 && errno != EEXIST) {
                return false;
            }
#endif
        }
        if (end == std::string::npos) {
            break;
        }
        start = end + 1;
    }
    return true;
}

std::vector<std::string> collectInsvFiles(const std::vector<std::string>& inputs) {
    std::vector<std::string> results;
    for (const auto& input : inputs) {
        if (isRegularFile(input)) {
            if (isInsvFile(input)) {
                results.push_back(input);
            }
            continue;
        }
        if (!isDirectory(input)) {
            continue;
        }

#ifdef _WIN32
        std::vector<std::string> stack;
        stack.push_back(input);
        while (!stack.empty()) {
            const std::string dir = stack.back();
            stack.pop_back();
            const std::string pattern = joinPath(dir, "*");
            struct _finddata_t entry {};
            intptr_t handle = _findfirst(pattern.c_str(), &entry);
            if (handle == -1) {
                continue;
            }
            do {
                const std::string name = entry.name;
                if (name == "." || name == "..") {
                    continue;
                }
                const std::string full_path = joinPath(dir, name);
                if (entry.attrib & _A_SUBDIR) {
                    stack.push_back(full_path);
                }
                else if (isInsvFile(full_path)) {
                    results.push_back(full_path);
                }
            } while (_findnext(handle, &entry) == 0);
            _findclose(handle);
        }
#else
        std::vector<std::string> stack;
        stack.push_back(input);
        while (!stack.empty()) {
            const std::string dir = stack.back();
            stack.pop_back();
            DIR* dirp = opendir(dir.c_str());
            if (!dirp) {
                continue;
            }
            struct dirent* dp;
            while ((dp = readdir(dirp)) != nullptr) {
                const std::string name = dp->d_name;
                if (name == "." || name == "..") {
                    continue;
                }
                const std::string full_path = joinPath(dir, name);
                if (isDirectory(full_path)) {
                    stack.push_back(full_path);
                }
                else if (isRegularFile(full_path) && isInsvFile(full_path)) {
                    results.push_back(full_path);
                }
            }
            closedir(dirp);
        }
#endif
    }
    std::sort(results.begin(), results.end());
    return results;
}

int RunBatchStitching(const std::vector<std::string>& input_files, const std::string& output_dir) {
    if (input_files.empty()) {
        std::cerr << "no .insv files found." << std::endl;
        return -1;
    }

    createDirectories(output_dir);

    for (const auto& input_file : input_files) {
        std::mutex mutex;
        std::condition_variable cond;
        bool is_finished = false;
        bool has_error = false;
        int stitch_progress = 0;

        const std::string output_path = joinPath(output_dir, getStem(input_file) + ".mp4");
        auto video_stitcher = std::make_shared<ins::VideoStitcher>();
        video_stitcher->SetInputPath({ input_file });
        video_stitcher->SetOutputPath(output_path);
        video_stitcher->SetStitchType(ins::STITCH_TYPE::OPTFLOW);
        video_stitcher->SetOutputSize(1920, 960);

        video_stitcher->SetStitchProgressCallback([&](int process, int error) {
            if (stitch_progress != process) {
                const std::string process_desc = "process = " + std::to_string(process) + std::string("%");
                std::cout << "\r" << process_desc << std::flush;
                stitch_progress = process;
            }

            if (stitch_progress == 100) {
                std::cout << std::endl;
                std::unique_lock<std::mutex> lck(mutex);
                cond.notify_one();
                is_finished = true;
            }
        });

        video_stitcher->SetStitchStateCallback([&](int error, const char* err_info) {
            std::cout << "error: " << err_info << std::endl;
            has_error = true;
            cond.notify_one();
        });

        std::cout << "start stitch " << input_file << std::endl;
        video_stitcher->StartStitch();

        std::unique_lock<std::mutex> lck(mutex);
        cond.wait(lck, [&] {
            std::cout << "progress: " << video_stitcher->GetStitchProgress() << "; finished: " << is_finished << std::endl;
            return is_finished || has_error;
        });

        std::cout << "end stitch " << input_file << std::endl;
    }

    return 0;
}

class StitchDelegate : public ins_camera::StreamDelegate {
public:
    StitchDelegate(const std::shared_ptr<ins::RealTimeStitcher>& stitcher) :stitcher_(stitcher) {
    }

    virtual ~StitchDelegate() {
    }

    void OnAudioData(const uint8_t* data, size_t size, int64_t timestamp) override {}

    void OnVideoData(const uint8_t* data, size_t size, int64_t timestamp, uint8_t streamType, int stream_index) override {
        stitcher_->HandleVideoData(data, size, timestamp, streamType, stream_index);
    }

    void OnGyroData(const std::vector<ins_camera::GyroData>& data) override {
        std::vector<ins::GyroData> data_vec(data.size());
        memcpy(data_vec.data(), data.data(), data.size() * sizeof(ins_camera::GyroData));
        stitcher_->HandleGyroData(data_vec);
    }

    void OnExposureData(const ins_camera::ExposureData& data) override {
        ins::ExposureData exposure_data{};
        exposure_data.exposure_time = data.exposure_time;
        exposure_data.timestamp = data.timestamp;
        stitcher_->HandleExposureData(exposure_data);
    }

private:
    std::shared_ptr<ins::RealTimeStitcher> stitcher_;
};

int main(int argc, char* argv[]) {
    ins::InitEnv();
    std::cout << "begin open camera" << std::endl;
    ins_camera::SetLogLevel(ins_camera::LogLevel::WARNING);
    ins::SetLogLevel(ins::InsLogLevel::WARNING);

    std::vector<std::string> input_args;
    std::string output_dir_arg;
    for (int i = 1; i < argc; i++) {
        const std::string arg = argv[i];
        if (arg == std::string("--debug")) {
            ins_camera::SetLogLevel(ins_camera::LogLevel::VERBOSE);
        }
        else if (arg == std::string("--log_file")) {
            const std::string log_file = argv[++i];
            ins_camera::SetLogPath(log_file);
        }
        else if (arg == std::string("--inputs") || arg == std::string("-inputs")) {
            while (i + 1 < argc) {
                std::string input_path = argv[i + 1];
                if (!input_path.empty() && input_path[0] == '-') {
                    break;
                }
                input_args.push_back(input_path);
                i++;
            }
        }
        else if (arg == std::string("--output") || arg == std::string("-output")) {
            output_dir_arg = argv[++i];
        }
    }

    if (!input_args.empty()) {
        const auto input_files = collectInsvFiles(input_args);
        const std::string output_dir = output_dir_arg.empty()
            ? joinPath(getCurrentWorkingDir(), "output")
            : output_dir_arg;
        return RunBatchStitching(input_files, output_dir);
    }

    ins_camera::DeviceDiscovery discovery;
    auto list = discovery.GetAvailableDevices();
    if (list.size() <= 0) {
        std::cerr << "no device found." << std::endl;
        discovery.FreeDeviceDescriptors(list);
        return -1;
    }

    for (const auto& camera : list) {
        std::cout << "serial:" << camera.serial_number << "\t"
            << ";camera type:" << camera.camera_name << "\t"
            << ";fw version:" << camera.fw_version << "\t"
            << std::endl;
    }

    auto cam = std::make_shared<ins_camera::Camera>(list[0].info);
    if (!cam->Open()) {
        std::cerr << "failed to open camera" << std::endl;
        return -1;
    }

    const auto serial_number = list[0].serial_number;

    discovery.FreeDeviceDescriptors(list);

    cv::Mat show_image_;
    std::thread show_thread_;
    std::mutex show_image_mutex_;
    bool is_stop_ = true;
    std::condition_variable show_image_cond_;

    std::shared_ptr<ins::RealTimeStitcher> stitcher = std::make_shared<ins::RealTimeStitcher>();
    ins::CameraInfo camera_info;
    auto preview_param = cam->GetPreviewParam();
    camera_info.cameraName = preview_param.camera_name;
    camera_info.decode_type = static_cast<ins::VideoDecodeType>(preview_param.encode_type);
    camera_info.offset = preview_param.offset;
    auto window_crop_info = preview_param.crop_info;
    camera_info.window_crop_info_.crop_offset_x = window_crop_info.crop_offset_x;
    camera_info.window_crop_info_.crop_offset_y = window_crop_info.crop_offset_y;
    camera_info.window_crop_info_.dst_width = window_crop_info.dst_width;
    camera_info.window_crop_info_.dst_height = window_crop_info.dst_height;
    camera_info.window_crop_info_.src_width = window_crop_info.src_width;
    camera_info.window_crop_info_.src_height = window_crop_info.src_height;
    // camera_info.gyro_timestamp = preview_param.delay_timestamp;
    // camera_info.sweep_timestamp = preview_param.sweep_time;

    stitcher->SetCameraInfo(camera_info);
    stitcher->SetStitchType(ins::STITCH_TYPE::DYNAMICSTITCH);
    stitcher->EnableFlowState(true);
    stitcher->SetOutputSize(960, 480);
    stitcher->SetStitchRealTimeDataCallback([&](uint8_t* data[4], int linesize[4], int width, int height, int format, int64_t timestamp) {
        std::unique_lock<std::mutex> lck(show_image_mutex_);
        show_image_ = cv::Mat(height, width, CV_8UC4, data[0]).clone();
        show_image_cond_.notify_one();
    });

    std::shared_ptr<ins_camera::StreamDelegate> delegate = std::make_shared<StitchDelegate>(stitcher);
    cam->SetStreamDelegate(delegate);

    std::cout << "Succeed to open camera..." << std::endl;

    std::cout << "Usage:" << std::endl;
    std::cout << "1: start preview live streaming:" << std::endl;
    std::cout << "2: stop preview live streaming:" << std::endl;

    int option = 0;
    while (true) {
        std::cout << "please enter index: ";
        std::cin >> option;
        if (option < 0 || option > 39) {
            std::cout << "Invalid index" << std::endl;
            continue;
        }

        if (option == 0) {
            break;
        }

        if (option == 1) {
            if (!is_stop_) {
                std::cout << "" << std::endl;
                continue;
            }
            ins_camera::LiveStreamParam param;
            param.video_resolution = ins_camera::VideoResolution::RES_1440_720P30;
            param.lrv_video_resulution = ins_camera::VideoResolution::RES_1440_720P30;
            param.video_bitrate = 1024 * 1024 / 2;
            param.enable_audio = false;
            param.using_lrv = false;
            if (cam->StartLiveStreaming(param)) {
                stitcher->StartStitch();
                std::cout << "successfully started live stream" << std::endl;
            }

            show_thread_ = std::thread([&]() {
                cv::namedWindow(window_name, cv::WINDOW_NORMAL);
                is_stop_ = false;
                while (!is_stop_)
                {
                    std::unique_lock<std::mutex> lck(show_image_mutex_);
                    show_image_cond_.wait(lck, [&]() {
                        return  is_stop_ || !show_image_.empty();
                    });

                    if (is_stop_) {
                        break;
                    }

                    auto temp = show_image_.clone();
                    show_image_ = cv::Mat();
                    lck.unlock();
                    cv::cvtColor(temp, temp, cv::COLOR_RGBA2BGRA);
                    cv::imshow(window_name, temp);
                    cv::waitKey(5);
                }
            });
        }

        if (option == 2) {
            std::unique_lock<std::mutex> lck(show_image_mutex_);
            is_stop_ = true;
            show_image_cond_.notify_one();
            lck.unlock();
            if (show_thread_.joinable()) {
                show_thread_.join();
            }
            cv::destroyWindow(window_name);
            if (cam->StopLiveStreaming()) {
                stitcher->CancelStitch();
                std::cout << "success!" << std::endl;
            }
            else {
                std::cerr << "failed to stop live." << std::endl;
            }
        }
    }
    std::unique_lock<std::mutex> lck(show_image_mutex_);
    is_stop_ = true;
    show_image_cond_.notify_one();
    lck.unlock();
    if (show_thread_.joinable()) {
        show_thread_.join();
    }
    cv::destroyWindow(window_name);
    cam->Close();
    return 0;
}