// English source keys and locale codes follow ALCOMD Desktop. Publisher text stays outside this catalog.
const messages = {
    'Color mode': { 'zh-CN': '颜色模式', 'ja-JP': 'カラーモード', 'zh-TW': '色彩模式', 'ko-KR': '색상 모드' },
    Language: { 'zh-CN': '界面语言(Language)', 'ja-JP': '言語設定(Language)', 'zh-TW': '介面語言', 'ko-KR': '언어' },
    System: { 'zh-CN': '跟随系统', 'ja-JP': 'システム設定', 'zh-TW': '跟隨系統', 'ko-KR': '시스템 설정' },
    Light: { 'zh-CN': '浅色', 'ja-JP': 'ライト', 'zh-TW': '淺色', 'ko-KR': '라이트' },
    Dark: { 'zh-CN': '深色', 'ja-JP': 'ダーク', 'zh-TW': '深色', 'ko-KR': '다크' },
    Close: { 'zh-CN': '关闭', 'ja-JP': '閉じる', 'zh-TW': '關閉', 'ko-KR': '닫기' },
    'Published by {publisher}': { 'zh-CN': '由 {publisher} 发布', 'ja-JP': '発行元：{publisher}', 'zh-TW': '由 {publisher} 發佈', 'ko-KR': '게시자 {publisher}' },
    'Extension listing': { 'zh-CN': '扩展目录', 'ja-JP': '拡張機能一覧', 'zh-TW': '擴充功能目錄', 'ko-KR': '확장 목록' },
    'Search extensions': { 'zh-CN': '搜索扩展', 'ja-JP': '拡張機能を検索', 'zh-TW': '搜尋擴充功能', 'ko-KR': '확장 검색' },
    Extensions: { 'zh-CN': '扩展', 'ja-JP': '拡張機能', 'zh-TW': '擴充功能', 'ko-KR': '확장' },
    Name: { 'zh-CN': '名称', 'ja-JP': '名前', 'zh-TW': '名稱', 'ko-KR': '이름' },
    Actions: { 'zh-CN': '操作', 'ja-JP': '操作', 'zh-TW': '操作', 'ko-KR': '작업' },
    'No matching extensions.': { 'zh-CN': '没有匹配的扩展。', 'ja-JP': '一致する拡張機能がありません。', 'zh-TW': '沒有符合的擴充功能。', 'ko-KR': '일치하는 확장이 없습니다.' },
    Install: { 'zh-CN': '安装', 'ja-JP': 'インストール', 'zh-TW': '安裝', 'ko-KR': '설치' },
    'Install {name} in ALCOMD': { 'zh-CN': '在 ALCOMD 中安装 {name}', 'ja-JP': 'ALCOMD で {name} をインストール', 'zh-TW': '在 ALCOMD 中安裝 {name}', 'ko-KR': 'ALCOMD에서 {name} 설치' },
    'Details for {name}': { 'zh-CN': '查看 {name} 的详情', 'ja-JP': '{name} の詳細', 'zh-TW': '查看 {name} 的詳細資料', 'ko-KR': '{name} 세부 정보' },
    'More actions for {name}': { 'zh-CN': '{name} 的更多操作', 'ja-JP': '{name} のその他の操作', 'zh-TW': '{name} 的更多操作', 'ko-KR': '{name} 추가 작업' },
    'Extension information': { 'zh-CN': '扩展信息', 'ja-JP': '拡張機能情報', 'zh-TW': '擴充功能資訊', 'ko-KR': '확장 정보' },
    Author: { 'zh-CN': '作者', 'ja-JP': '作者', 'zh-TW': '作者', 'ko-KR': '작성자' },
    Keywords: { 'zh-CN': '关键词', 'ja-JP': 'キーワード', 'zh-TW': '關鍵字', 'ko-KR': '키워드' },
    License: { 'zh-CN': '许可证', 'ja-JP': 'ライセンス', 'zh-TW': '授權條款', 'ko-KR': '라이선스' },
    'View license': { 'zh-CN': '查看许可证', 'ja-JP': 'ライセンスを表示', 'zh-TW': '檢視授權條款', 'ko-KR': '라이선스 보기' },
    'Extension source URL': { 'zh-CN': '扩展源地址', 'ja-JP': '拡張ソースの URL', 'zh-TW': '擴充功能來源網址', 'ko-KR': '확장 소스 URL' },
    Copy: { 'zh-CN': '复制', 'ja-JP': 'コピー', 'zh-TW': '複製', 'ko-KR': '복사' },
    'Copy URL': { 'zh-CN': '复制地址', 'ja-JP': 'URL をコピー', 'zh-TW': '複製網址', 'ko-KR': 'URL 복사' },
    'URL copied.': { 'zh-CN': '已复制地址。', 'ja-JP': 'URL をコピーしました。', 'zh-TW': '已複製網址。', 'ko-KR': 'URL을 복사했습니다.' },
    'Copy the selected source URL manually.': { 'zh-CN': '请手动复制已选中的扩展源地址。', 'ja-JP': '選択した拡張ソースの URL を手動でコピーしてください。', 'zh-TW': '請手動複製選取的來源網址。', 'ko-KR': '선택한 소스 URL을 직접 복사하세요.' },
    'Download extension': { 'zh-CN': '下载扩展', 'ja-JP': '拡張機能をダウンロード', 'zh-TW': '下載擴充功能', 'ko-KR': '확장 다운로드' },
};

export function resolveLocale(selection, browserLocale = globalThis.navigator?.language ?? '') {
    if (selection === 'en-US' || selection === 'zh-CN' || selection === 'ja-JP' || selection === 'ko-KR' || selection === 'zh-TW') return selection;

    const language = browserLocale.replaceAll('_', '-').toLowerCase().split('-')[0];
    if (language === 'ko') return 'ko-KR';
    if (/^zh[-_](tw|hk|mo|hant)\b/i.test(browserLocale)) return 'zh-TW';
    if (language === 'zh') return 'zh-CN';
    if (language === 'ja') return 'ja-JP';
    return 'en-US';
}

export function createTranslator(locale) {
    return (message, values) => {
        const pattern = messages[message]?.[locale] ?? message;
        return pattern.replace(/\{([a-zA-Z][a-zA-Z0-9]*)\}/g, (placeholder, name) => String(values?.[name] ?? placeholder));
    };
}
