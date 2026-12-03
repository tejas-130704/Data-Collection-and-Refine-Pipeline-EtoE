sudo apt-get install ./libMediaSDK-dev*-amd64.deb 
# main.cc will be in example folder
g++ main.cc -std=c++11 -lMediaSDK -lpthread -o testSDKDemo
./testSDKDemo -inputs test/*.insv -output result.mp4
