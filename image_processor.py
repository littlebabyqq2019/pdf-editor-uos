import os
import cv2
import numpy as np
from PIL import Image
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
import zipfile
from datetime import datetime
import io
import fitz  # PyMuPDF
from skimage.filters import threshold_sauvola
from skimage.morphology import thin

# 去背景默认参数与预设（供后端处理与前端设置面板共用）
DEFAULT_BACKGROUND_CONFIG = {
    'saturation': 0,            # 饱和度 0-200%，0 为纯黑白
    'brightness': 10,           # 亮度 -50 ~ 50
    'contrast': 130,            # 对比度 50-200%
    'background_strength': 65,  # 背景去除强度 0-100
    'threshold_k': 0.18,        # Sauvola 灵敏度 0.05-0.40，越大文字越黑
    'window_size': 51,          # 局部自适应窗口（奇数）
    'denoise': 1,               # 去噪强度 0-3
    'boldness': 0,              # 文字加粗 0-2
    'perspective': True         # 自动透视矫正
}

BACKGROUND_PRESETS = {
    'light': {
        'name': '轻度', 'desc': '原件较清晰、轻微偏色',
        'saturation': 20, 'brightness': 8, 'contrast': 115,
        'background_strength': 35, 'threshold_k': 0.12,
        'denoise': 0, 'boldness': 0, 'perspective': True
    },
    'standard': {
        'name': '标准', 'desc': '通用手机拍摄文档',
        'saturation': 0, 'brightness': 10, 'contrast': 130,
        'background_strength': 65, 'threshold_k': 0.18,
        'denoise': 1, 'boldness': 0, 'perspective': True
    },
    'medium': {
        'name': '较强', 'desc': '背景复杂、光照不均',
        'saturation': 0, 'brightness': 15, 'contrast': 150,
        'background_strength': 80, 'threshold_k': 0.22,
        'denoise': 2, 'boldness': 1, 'perspective': True
    },
    'strong': {
        'name': '强力', 'desc': '深色背景、阴影严重',
        'saturation': 0, 'brightness': 20, 'contrast': 170,
        'background_strength': 95, 'threshold_k': 0.28,
        'denoise': 3, 'boldness': 1, 'perspective': True
    }
}

class ImageProcessor:
    def __init__(self, upload_folder='uploads', processed_folder='processed'):
        self.upload_folder = upload_folder
        self.processed_folder = processed_folder
    
    def remove_background(self, session_id, files, config=None):
        """去背景处理"""
        try:
            processed_files = []
            processed_dir = os.path.join(self.processed_folder, session_id)
            os.makedirs(processed_dir, exist_ok=True)
            
            for file_info in files:
                if file_info['type'] == '扫描型PDF':
                    input_path = os.path.join(self.upload_folder, session_id, file_info['filename'])
                    output_filename = f"去背景-{file_info['filename']}"
                    output_path = os.path.join(processed_dir, output_filename)
                    
                    self._remove_background_from_pdf(input_path, output_path, config)
                    processed_files.append(output_filename)
            
            if len(processed_files) == 1:
                return {'success': True, 'download_file': processed_files[0]}
            elif len(processed_files) > 1:
                zip_filename = '去背景.zip'
                zip_path = os.path.join(processed_dir, zip_filename)
                self._create_zip(processed_dir, processed_files, zip_path)
                return {'success': True, 'download_file': zip_filename}
            else:
                return {'error': '没有可处理的扫描型PDF文件'}
                
        except Exception as e:
            return {'error': f'处理失败: {str(e)}'}
    
    def images_to_pdf(self, session_id, files):
        """图片转PDF"""
        try:
            processed_dir = os.path.join(self.processed_folder, session_id)
            os.makedirs(processed_dir, exist_ok=True)
            
            # 筛选图片文件
            image_files = [f for f in files if f['type'] == 'image']
            
            if not image_files:
                return {'error': '没有图片文件需要转换'}
            
            # 生成文件名
            today = datetime.now().strftime('%Y%m%d')
            counter = 1
            
            # 检查当天已有的文件数量
            while True:
                filename = f"{today}{counter:02d}.pdf"
                output_path = os.path.join(processed_dir, filename)
                if not os.path.exists(output_path):
                    break
                counter += 1
            
            # 转换图片为PDF
            self._convert_images_to_pdf(session_id, image_files, output_path)
            
            return {'success': True, 'download_file': filename}
            
        except Exception as e:
            return {'error': f'处理失败: {str(e)}'}
    
    def _remove_background_from_pdf(self, input_path, output_path, config=None):
        """从PDF中去除背景并进行优化处理"""
        doc = fitz.open(input_path)
        new_doc = fitz.open()
        
        print(f"[INFO] 开始处理PDF: {input_path}, 共 {len(doc)} 页")
        print(f"[INFO] 去背景参数: {config or DEFAULT_BACKGROUND_CONFIG}")
        
        # A4尺寸（300 DPI）：2480 x 3508 像素
        a4_width_px = 2480
        a4_height_px = 3508
        a4_width_pt = a4_width_px * 72 / 300
        a4_height_pt = a4_height_px * 72 / 300

        for page_num in range(len(doc)):
            page = doc[page_num]
            print(f"[INFO] 处理第 {page_num + 1}/{len(doc)} 页...")
            
            # 以 300 DPI 渲染，直接匹配打印/扫描分辨率，避免先渲染再放大的模糊
            mat = fitz.Matrix(300.0 / 72.0, 300.0 / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img_data = pix.tobytes("png")
            
            # 使用OpenCV处理图片
            nparr = np.frombuffer(img_data, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            
            if img is None:
                print(f"[WARNING] 第 {page_num + 1} 页图像解码失败，跳过")
                continue
            
            print(f"[DEBUG] 原始图像尺寸: {img.shape}")
            
            # 去除背景并进行优化处理
            img_processed = self._clean_background(img, config)
            
            print(f"[DEBUG] 处理后图像尺寸: {img_processed.shape}")
            
            # ========== 将处理后的图片放置到A4页面 ==========
            proc_h, proc_w = img_processed.shape[:2]
            a4_ratio = a4_width_px / a4_height_px
            proc_ratio = proc_w / proc_h

            if abs(proc_ratio - a4_ratio) / a4_ratio <= 0.02:
                # 比例与A4一致：直接铺满A4页面，由PDF渲染时缩放，避免二次重采样损失清晰度
                canvas_img = img_processed
                image_rect = fitz.Rect(0, 0, a4_width_pt, a4_height_pt)
                print(f"[DEBUG] 页面比例与A4一致，直接铺满输出")
            else:
                # 比例不同：等比缩放后居中放到白色A4背景（留1cm边距）
                margin_px = 118
                available_width = a4_width_px - 2 * margin_px
                available_height = a4_height_px - 2 * margin_px
                scale = min(available_width / proc_w, available_height / proc_h)
                new_w = int(proc_w * scale)
                new_h = int(proc_h * scale)
                interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                resized = cv2.resize(img_processed, (new_w, new_h), interpolation=interpolation)
                canvas_img = np.ones((a4_height_px, a4_width_px, 3), dtype=np.uint8) * 255
                x_offset = (a4_width_px - new_w) // 2
                y_offset = (a4_height_px - new_h) // 2
                canvas_img[y_offset:y_offset + new_h, x_offset:x_offset + new_w] = resized
                image_rect = fitz.Rect(0, 0, a4_width_pt, a4_height_pt)
                print(f"[DEBUG] 按比例缩放并居中到A4: {proc_w}x{proc_h} -> {new_w}x{new_h}")

            # 二值/黑白图像使用PNG无损编码，避免JPEG振铃产生的灰色边缘（打印更清晰、省墨）
            _, img_encoded = cv2.imencode('.png', canvas_img)
            img_bytes = img_encoded.tobytes()

            new_page = new_doc.new_page(width=a4_width_pt, height=a4_height_pt)
            new_page.insert_image(image_rect, stream=img_bytes)
            
            print(f"[INFO] 第 {page_num + 1} 页处理完成，已输出到A4页面")
        
        # 保存处理后的PDF
        print(f"[INFO] 保存处理后的PDF: {output_path}")
        new_doc.save(output_path, garbage=4, deflate=True)
        new_doc.close()
        doc.close()
        print(f"[INFO] PDF处理完成！")
    
    def _clean_background(self, img, config=None):
        """文档扫描优化：透视矫正→去色提亮→背景归一化→自适应二值化→连通域去噪

        参数可通过「设置 → 去背景设置」调整，默认值为 DEFAULT_BACKGROUND_CONFIG。
        """
        cfg = dict(DEFAULT_BACKGROUND_CONFIG)
        if config:
            cfg.update({k: v for k, v in config.items() if v is not None})

        def clamp(value, lo, hi):
            try:
                return max(lo, min(hi, float(value)))
            except (TypeError, ValueError):
                return lo

        # ========== 辅助函数定义 ==========
        def order_points(pts):
            """对四个点排序：左上、右上、右下、左下"""
            rect = np.zeros((4, 2), dtype="float32")
            s = pts.sum(axis=1)
            rect[0] = pts[np.argmin(s)]
            rect[2] = pts[np.argmax(s)]
            diff = np.diff(pts, axis=1)
            rect[1] = pts[np.argmin(diff)]
            rect[3] = pts[np.argmax(diff)]
            return rect

        def four_point_transform(image, pts, margin_cm=1.0):
            """四点透视变换，保留指定边距（单位：厘米）"""
            rect = order_points(pts)
            (tl, tr, br, bl) = rect

            widthA = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
            widthB = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
            maxWidth = max(int(widthA), int(widthB))
            heightA = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
            heightB = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
            maxHeight = max(int(heightA), int(heightB))

            img_h, img_w = image.shape[:2]
            estimated_dpi = max(img_w / 8.27, img_h / 11.69)
            margin_pixels = int(margin_cm * estimated_dpi / 2.54)

            center = np.mean(rect, axis=0)
            expanded_rect = np.zeros_like(rect)
            for i in range(4):
                direction = rect[i] - center
                direction_norm = direction / (np.linalg.norm(direction) + 1e-6)
                expanded_rect[i] = rect[i] + direction_norm * margin_pixels
                expanded_rect[i, 0] = np.clip(expanded_rect[i, 0], 0, img_w - 1)
                expanded_rect[i, 1] = np.clip(expanded_rect[i, 1], 0, img_h - 1)

            (tl, tr, br, bl) = expanded_rect
            widthA = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
            widthB = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
            maxWidth = max(int(widthA), int(widthB))
            heightA = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
            heightB = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
            maxHeight = max(int(heightA), int(heightB))

            dst = np.array([
                [0, 0], [maxWidth - 1, 0],
                [maxWidth - 1, maxHeight - 1], [0, maxHeight - 1]], dtype="float32")
            M = cv2.getPerspectiveTransform(expanded_rect, dst)
            warped = cv2.warpPerspective(image, M, (maxWidth, maxHeight))
            return warped

        # ========== 步骤1：文档边缘检测和透视矫正（可关闭） ==========
        img_h, img_w = img.shape[:2]
        warped = img
        if cfg.get('perspective', True):
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            blurred = cv2.GaussianBlur(gray, (5, 5), 0)
            edged1 = cv2.Canny(blurred, 50, 150)
            edged2 = cv2.Canny(blurred, 75, 200)
            edged = cv2.bitwise_or(edged1, edged2)
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
            edged = cv2.dilate(edged, kernel, iterations=1)

            contours, _ = cv2.findContours(edged.copy(), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]
            quad = None
            for c in contours:
                peri = cv2.arcLength(c, True)
                approx = cv2.approxPolyDP(c, 0.02 * peri, True)
                if len(approx) != 4:
                    continue
                quad_temp = approx.reshape(4, 2).astype("float32")
                img_area = float(img_h * img_w)
                quad_area = cv2.contourArea(approx)
                area_ratio = quad_area / img_area if img_area > 0 else 0.0
                rect = order_points(quad_temp)
                (tl, tr, br, bl) = rect
                avg_width = (np.hypot(br[0] - bl[0], br[1] - bl[1]) +
                             np.hypot(tr[0] - tl[0], tr[1] - tl[1])) / 2.0
                avg_height = (np.hypot(tr[0] - br[0], tr[1] - br[1]) +
                              np.hypot(tl[0] - bl[0], tl[1] - bl[1])) / 2.0
                aspect = avg_width / (avg_height + 1e-6)
                edge_threshold = min(img_w, img_h) * 0.08
                is_page_boundary = (
                    np.min(rect[:, 0]) < edge_threshold and
                    np.max(rect[:, 0]) > (img_w - edge_threshold) and
                    np.min(rect[:, 1]) < edge_threshold and
                    np.max(rect[:, 1]) > (img_h - edge_threshold)
                )
                if area_ratio >= 0.85 and 0.2 <= aspect <= 5.0 and is_page_boundary:
                    quad = quad_temp
                    break
            if quad is not None:
                warped = four_point_transform(img, quad, margin_cm=1.0)
                print(f"[DEBUG] 已执行透视矫正")
            else:
                print(f"[DEBUG] 跳过透视裁切，保留完整页面内容")

        # ========== 步骤2：去色（饱和度）+ 亮度 / 对比度调整 ==========
        saturation = clamp(cfg['saturation'], 0, 200) / 100.0
        if saturation < 1.0:
            hsv = cv2.cvtColor(warped, cv2.COLOR_BGR2HSV).astype(np.float32)
            hsv[:, :, 1] = np.clip(hsv[:, :, 1] * saturation, 0, 255)
            warped = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)

        brightness = clamp(cfg['brightness'], -50, 50) * 2.55
        contrast = clamp(cfg['contrast'], 50, 200) / 100.0
        adjusted = np.clip(warped.astype(np.float32) * contrast + brightness, 0, 255).astype(np.uint8)
        gray_warped = cv2.cvtColor(adjusted, cv2.COLOR_BGR2GRAY)

        # ========== 步骤3：背景归一化（去除复杂背景与光照不均） ==========
        strength = clamp(cfg['background_strength'], 0, 100) / 100.0
        clip_limit = 1.0 + strength * 1.2  # 限制CLAHE强度，避免放大照片纹理噪点
        enhanced = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8)).apply(gray_warped)

        if strength > 0:
            sigma = 8.0 + strength * 52.0
            background = cv2.GaussianBlur(enhanced, (0, 0), sigmaX=sigma, sigmaY=sigma)
            normalized = cv2.divide(enhanced, background, scale=255)
        else:
            normalized = enhanced

        # 按 1%/99% 分位数温和拉伸，避免极端像素导致二值化阈值漂移
        lo, hi = np.percentile(normalized, (1, 99))
        if hi - lo > 10:
            normalized = np.clip((normalized.astype(np.float32) - lo) * 255.0 / (hi - lo), 0, 255).astype(np.uint8)
        else:
            normalized = normalized.astype(np.uint8)

        # ========== 步骤4：Sauvola 自适应二值化（白底黑字） ==========
        k = clamp(cfg['threshold_k'], 0.05, 0.40)
        window_size = int(clamp(cfg.get('window_size', 51), 15, 151))
        if window_size % 2 == 0:
            window_size += 1
        try:
            thresh = threshold_sauvola(normalized, window_size=window_size, k=k)
            binary = (normalized > thresh).astype(np.uint8) * 255
        except Exception as e:
            print(f"[DEBUG] Sauvola失败，使用Otsu: {e}")
            _, binary = cv2.threshold(normalized, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        # ========== 步骤5：连通域去噪（只删小黑点，不损伤文字笔画） ==========
        denoise = int(clamp(cfg['denoise'], 0, 3))
        if denoise > 0:
            min_area = (0, 3, 8, 16)[denoise]
            ink = (binary == 0).astype(np.uint8)
            count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
            keep = np.zeros(count, dtype=np.uint8)
            for idx in range(1, count):
                if stats[idx, cv2.CC_STAT_AREA] >= min_area:
                    keep[idx] = 255
            binary = np.where(keep[labels] > 0, 0, 255).astype(np.uint8)

        # ========== 步骤6：文字加粗（可选，增强浅色/细笔画） ==========
        boldness = int(clamp(cfg['boldness'], 0, 2))
        if boldness > 0:
            binary = cv2.dilate(binary, np.ones((boldness + 1, boldness + 1), np.uint8), iterations=1)

        # ========== 步骤7：质量检查与后备方案 ==========
        black_ratio = np.sum(binary == 0) / binary.size
        white_ratio = np.sum(binary == 255) / binary.size
        print(f"[DEBUG] 二值化结果 - 黑色占比: {black_ratio:.2%}, 白色占比: {white_ratio:.2%}")

        if black_ratio < 0.003 or black_ratio > 0.45:
            print(f"[DEBUG] 二值化结果异常，使用增强灰度图")
            result = cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)
        else:
            # 输出纯黑白图像，不做二值化后的锐化（避免灰边和费墨）
            result = cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)

        print(f"[DEBUG] 处理完成，输出尺寸: {result.shape}")
        return result

    def _perspective_correction(self, img):
        """保守裁掉黑边，避免过度裁剪内容"""
        h, w = img.shape[:2]
        def strip_black_borders(img_gray, thresh=10, max_ratio=0.95):
            hh, ww = img_gray.shape
            top, bottom, left, right = 0, hh, 0, ww
            # 顶部
            while top < bottom:
                if (img_gray[top, :] < thresh).mean() > max_ratio:
                    top += 1
                else:
                    break
            # 底部
            while bottom - 1 > top:
                if (img_gray[bottom - 1, :] < thresh).mean() > max_ratio:
                    bottom -= 1
                else:
                    break
            # 左侧
            while left < right:
                if (img_gray[:, left] < thresh).mean() > max_ratio:
                    left += 1
                else:
                    break
            # 右侧
            while right - 1 > left:
                if (img_gray[:, right - 1] < thresh).mean() > max_ratio:
                    right -= 1
                else:
                    break
            return img_gray[top:bottom, left:right]
        cropped = strip_black_borders(img)
        # 保底检查：若裁剪后面积过小，则回退为原图
        if cropped.size == 0:
            return img
        area_ratio = (cropped.shape[0] * cropped.shape[1]) / float(h * w)
        if area_ratio < 0.6:  # 保守阈值，避免过度裁剪
            return img
        return cropped
    
    def _convert_images_to_pdf(self, session_id, image_files, output_path):
        """将多个图片转换为PDF，优化文件大小"""
        # A4尺寸 (210mm x 297mm) 在300dpi下的像素尺寸
        a4_width = 2480  # 210mm * 300dpi / 25.4
        a4_height = 3508  # 297mm * 300dpi / 25.4
        
        c = canvas.Canvas(output_path, pagesize=A4)
        
        for file_info in image_files:
            image_path = os.path.join(self.upload_folder, session_id, file_info['filename'])
            
            try:
                # 打开图片
                with Image.open(image_path) as img:
                    # 转换为RGB模式
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    
                    # 计算缩放比例以适应A4页面
                    img_width, img_height = img.size
                    scale_w = a4_width / img_width
                    scale_h = a4_height / img_height
                    scale = min(scale_w, scale_h)
                    
                    # 计算新尺寸
                    new_width = int(img_width * scale)
                    new_height = int(img_height * scale)
                    
                    # 调整图片大小，使用更高效的重采样方法
                    img_resized = img.resize((new_width, new_height), Image.Resampling.LANCZOS)
                    
                    # 计算居中位置
                    x = (A4[0] - new_width * 72 / 300) / 2  # 转换为点单位
                    y = (A4[1] - new_height * 72 / 300) / 2
                    
                    # 将PIL图片转换为ReportLab可用的格式，使用JPEG压缩
                    img_buffer = io.BytesIO()
                    # 使用JPEG格式和85%质量以减少文件大小
                    img_resized.save(img_buffer, format='JPEG', quality=85, optimize=True, dpi=(300, 300))
                    img_buffer.seek(0)
                    
                    # 添加图片到PDF
                    c.drawImage(ImageReader(img_buffer), x, y, 
                              width=new_width * 72 / 300, 
                              height=new_height * 72 / 300)
                    
                    # 添加新页面（除了最后一张图片）
                    if file_info != image_files[-1]:
                        c.showPage()
                        
            except Exception as e:
                print(f"处理图片 {file_info['filename']} 时出错: {e}")
                continue
        
        c.save()
    
    def _create_zip(self, base_dir, filenames, zip_path):
        """创建ZIP文件"""
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for filename in filenames:
                file_path = os.path.join(base_dir, filename)
                if os.path.exists(file_path):
                    zipf.write(file_path, filename)
