SALEMATE
Hệ thống phân tích sản phẩm và khuyến nghị bán hàng thông minh
1. Giới thiệu dự án
SaleMate là website hỗ trợ người bán phân tích dữ liệu bán hàng, đánh giá mức độ đóng góp của sản phẩm, đề xuất hành động kinh doanh, dự báo lượng bán và gợi ý sản phẩm mua kèm.
Hệ thống được xây dựng bằng Python kết hợp với giao diện NiceGUI, giúp người dùng dễ dàng thao tác mà không cần có kiến thức lập trình.
2. Yêu cầu môi trường
- Python 3.12.
-	Visual Studio Code hoặc công cụ lập trình Python tương đương.
-	Trình duyệt Google Chrome hoặc Microsoft Edge.
-	Kết nối Internet khi cài đặt thư viện lần đầu.
3. Hướng dẫn cài đặt và khởi chạy
- Bước 1. Chuẩn bị thư mục
Giải nén toàn bộ thư mục SaleMate. Mở Visual Studio Code, chọn File → Open Folder và mở thư mục chứa file app.py.
Chọn Terminal → New Terminal.
- Bước 2. Tạo môi trường Python
py -3.12 -m venv .venv
- Bước 3. Cài đặt các thư viện
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
- Bước 4. Khởi chạy chương trình
.\.venv\Scripts\python.exe app.py
Truy cập website tại địa chỉ:
http://127.0.0.1:8080
Giữ Terminal hoạt động trong suốt quá trình sử dụng website.
Để dừng chương trình, nhấn Ctrl + C tại Terminal. Những lần sử dụng tiếp theo chỉ cần thực hiện lại Bước 4.
4. Cấu trúc thư mục
Tệp	Chức năng
- app.py	Xây dựng giao diện và kết nối các chức năng.
- retail.py	Xử lý dữ liệu, tính KPI, phân nhóm ABC và tạo khuyến nghị bán hàng.
- models.py	Dự báo lượng bán, gợi ý mua kèm và đánh giá thuật toán.
- requirements.txt	Danh sách các thư viện cần cài đặt.
- online_retail.csv.gz	Bộ dữ liệu bán hàng tích hợp sẵn.
- HUONG_DAN.md	Hướng dẫn sử dụng trên website.
- README.md	Giới thiệu và hướng dẫn khởi chạy dự án.
5. Các thư viện sử dụng
- Thư viện	Mục đích
- NiceGUI	Xây dựng giao diện website.
- pandas	Đọc, làm sạch và phân tích dữ liệu.
- NumPy	Hỗ trợ tính toán và phân nhóm sản phẩm.
- scikit-learn	Xây dựng mô hình dự báo Random Forest.
- mlxtend	Áp dụng thuật toán FP-Growth.
- sqlite3	Lưu trữ trạng thái, đơn mô phỏng và kết quả mô hình.
6. Hướng dẫn sử dụng website
  - 6.1. Tổng quan
-	Chọn kỳ phân tích và quốc gia.
-	Theo dõi doanh thu, sản lượng, số hóa đơn và giá trị đơn hàng trung bình.
-	Quan sát biểu đồ xu hướng doanh thu và cơ cấu nhóm sản phẩm ABC.
  - 6.2. Sản phẩm
- Tìm kiếm theo tên hoặc mã sản phẩm (SKU).
-	Lọc theo nhóm A, B hoặc C.
-	Nhấn vào tên sản phẩm để xem thông tin chi tiết.
-	Xuất bảng kết quả dưới dạng CSV.
  - 6.3. Hành động
-	Xem danh sách sản phẩm cần rà soát hoặc ưu tiên phát triển.
-	Đọc số liệu và căn cứ của từng khuyến nghị.
-	Cập nhật trạng thái, nhập ghi chú và nhấn Lưu.
  - 6.4. Gợi ý mua kèm
-	Nhấn Huấn luyện & đánh giá để chạy thuật toán FP-Growth nếu chưa có kết quả.
-	Xem danh sách các cặp sản phẩm thường được mua cùng nhau.
-	Xem các chỉ số Support, Confidence, Lift và kết quả đánh giá.
-	Nhấn Thử trong giỏ hàng để trải nghiệm gợi ý.
  - 6.5. Dự báo
-	Chọn sản phẩm cần dự báo.
-	Nhấn Tính dự báo.
-	Xem lượng bán ước tính cho tuần tiếp theo, phương pháp dự báo được lựa chọn và sai số nếu đủ dữ liệu.
  - 6.6. Cửa hàng demo
-	Tìm kiếm sản phẩm và nhấn dấu + để thêm vào giỏ hàng.
-	Quan sát danh sách sản phẩm được gợi ý mua kèm.
-	Thêm hoặc điều chỉnh số lượng sản phẩm.
-	Nhấn Tạo đơn demo để hoàn tất đơn hàng mô phỏng.
  - 6.7. Dữ liệu & kiểm tra
-	Kiểm tra chất lượng dữ liệu đầu vào.
-	Xem số dòng hợp lệ và số dòng bị loại.
-	Tải dữ liệu mới theo cấu trúc mẫu nếu cần.
-	Xuất báo cáo kết quả phân tích.
-	Nhấn Dùng lại nguồn đi kèm để khôi phục dữ liệu ban đầu.
7. Gợi ý trải nghiệm nhanh
Để trải nghiệm các chức năng chính của SaleMate, người dùng có thể thực hiện theo trình tự:
 - 1.	Mở trang Tổng quan.
 - 2.	Chọn kỳ phân tích 28 ngày cuối và quốc gia France.
 - 3.	Tìm sản phẩm RABBIT NIGHT LIGHT (SKU: 23084).
 - 4.	Xem danh sách khuyến nghị tại trang Hành động.
 - 5.	Thực hiện dự báo lượng bán.
 - 6.	Huấn luyện và xem kết quả gợi ý mua kèm.
 - 7.	Trải nghiệm giỏ hàng tại Cửa hàng demo.
 - 8. Nguồn dữ liệu
  - Tên bộ dữ liệu: Online Retail.
  -	Nguồn: UCI Machine Learning Repository.
  -	Số dòng dữ liệu gốc: 541.909.
  -	Thời gian: 01/12/2010 – 09/12/2011.
  -	Đơn vị tiền tệ: GBP (£).
  -	Link: https://archive.ics.uci.edu/dataset/352/online+retail
Dữ liệu đã được tích hợp sẵn trong thư mục dự án. Người dùng không cần tải thêm để trải nghiệm website.
9. Kiểm thử chương trình
Chạy lệnh sau tại Terminal:
.\.venv\Scripts\python.exe app.py --check
Kết quả kiểm tra được lưu tại .salemate/check_report.json.
10. Lưu ý
-	Website hoạt động cục bộ trên máy tính.
-	Doanh thu hiển thị là doanh thu gộp hàng hóa, không phải lợi nhuận.
-	Dự báo và gợi ý mua kèm sử dụng lịch sử của nguồn dữ liệu đang được nạp.
-	Các khuyến nghị và kết quả dự báo mang tính hỗ trợ quyết định.
-	Cửa hàng demo không thực hiện thanh toán thật và không làm thay đổi dữ liệu bán hàng lịch sử.
________________________________________
SaleMate – Phân tích dữ liệu, thấu hiểu sản phẩm, hỗ trợ quyết định kinh doanh.
