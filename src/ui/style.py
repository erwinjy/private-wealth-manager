STYLE = """
QMainWindow, QWidget { background: #f5f7f4; color: #253d32; font-family: "Microsoft YaHei UI", "PingFang SC"; font-size: 13px; }
QFrame#sidebar { background: #142f26; border: none; }
QFrame#sidebar QLabel { background: transparent; color: #bdd0c3; }
QFrame#sidebar QLabel#brand { color: #faf8ec; font-size: 22px; font-weight: 700; }
QListWidget#nav { background: transparent; border: 0; color: #c3d2c9; outline: 0; font-size: 15px; }
QListWidget#nav::item { padding: 16px 18px; margin: 3px 10px; border-radius: 8px; }
QListWidget#nav::item:selected { background: #315144; color: #ffffff; }
QListWidget#nav::item:hover { background: #244638; }
QLabel#pageTitle { font-size: 29px; font-weight: 700; }
QLabel#subtitle { color: #829087; font-size: 12px; }
QLabel#sectionTitle { font-size: 16px; font-weight: 600; background: transparent; }
QFrame#panel, QFrame#metricCard { background: white; border: 1px solid #e2e8e1; border-radius: 12px; }
QFrame#panel QLabel, QFrame#metricCard QLabel { background: transparent; }
QFrame#heroCard { background: #204e3e; border-radius: 12px; }
QFrame#heroCard QLabel { background: transparent; color: #e6efe8; }
QLabel#metricTitle { color: #7b8b80; font-size: 13px; }
QLabel#metricValue { font-size: 27px; font-weight: 600; color: #245840; }
QLabel#heroValue { font-size: 34px; font-weight: 600; color: white; }
QLabel#metricNote { color: #8b998f; font-size: 11px; }
QPushButton { background: #ffffff; border: 1px solid #d7e1d8; border-radius: 7px; padding: 9px 15px; }
QPushButton:hover { background: #e9f0e9; border-color: #8bb098; }
QPushButton:disabled { color: #9ca89e; background: #edf0ec; }
QPushButton#primary { background: #245f49; border-color: #245f49; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #33745a; }
QLineEdit, QComboBox, QDateEdit, QPlainTextEdit, QTextEdit { background: white; border: 1px solid #d9e2d9; border-radius: 6px; padding: 7px; selection-background-color: #327455; }
QTableWidget { background: white; alternate-background-color: #f8faf7; border: 1px solid #e1e8df; border-radius: 6px; gridline-color: #edf1e9; selection-background-color: #e2efe4; selection-color: #243b2e; }
QHeaderView::section { background: #eef3ec; color: #61766a; border: 0; padding: 10px; }
QTableWidget::item { padding: 5px; }
QCheckBox { spacing: 7px; }
QScrollArea { border: none; background: transparent; }
QTabWidget::pane { border: 1px solid #e0e6dd; }
QTabBar::tab { padding: 8px 20px; background: #e9eee6; }
QTabBar::tab:selected { background: white; }
QStatusBar { background: #f5f7f4; color: #748578; }
QToolTip { background: #ffffff; color: #203d2c; border: 1px solid #acc1ad; }
"""

STYLE += """
QMainWindow, QWidget { background: #f7f6f2; font-size: 14px; color: #30433a; }
QFrame#sidebar { background: #eeeee5; border-right: 1px solid #e1e4d9; }
QFrame#sidebar QLabel { color: #728174; }
QFrame#sidebar QLabel#brand { color: #284c3b; font-size: 22px; }
QListWidget#nav { color: #637568; font-size: 15px; }
QListWidget#nav::item { padding: 14px 18px; margin: 5px 10px; border-radius: 12px; }
QListWidget#nav::item:selected { background: #dce7d8; color: #245740; font-weight: 600; }
QListWidget#nav::item:hover { background: #e4eadf; }
QLabel#pageTitle { font-size: 30px; }
QFrame#heroCard { background: #285b46; border-radius: 18px; }
QFrame#panel, QFrame#metricCard { border: 1px solid #e5e7de; border-radius: 16px; }
QFrame#welcomePanel { background: #efefe2; border: none; border-radius: 14px; padding: 12px; }
QFrame#welcomePanel QLabel { background: transparent; }
QFrame#institutionCard { background: #ffffff; border: 1px solid #e2e5da; border-radius: 14px; }
QFrame#institutionCard QLabel { background: transparent; }
QLabel#institutionValue { font-size: 24px; font-weight: 600; color: #315c43; }
QPushButton { border-radius: 10px; padding: 10px 17px; }
QPushButton#primary { background: #2c634b; border-color: #2c634b; }
QLineEdit, QComboBox, QDateEdit { border-radius: 9px; padding: 9px; }
QHeaderView::section { background: #f0f2eb; padding: 12px 8px; }
QTableWidget { alternate-background-color: #fafbf7; border-color: #e4e7dc; border-radius: 12px; }
QCheckBox { background: transparent; spacing: 9px; }
QStatusBar { background: #f7f6f2; }
QPushButton#compactAction { padding: 6px 9px; font-size: 12px; }
QPushButton { background: #ffffff; border: 1px solid #dfe5dc; border-radius: 12px; padding: 11px 18px; min-height: 18px; }
QPushButton:hover { background: #f1f5ee; border-color: #9ab4a2; color: #1f513a; }
QPushButton:pressed { background: #e5eee5; }
QPushButton#primary { border-radius: 12px; padding: 12px 20px; }
QPushButton#quiet { background: transparent; border: none; color: #557064; padding: 8px 8px; }
QPushButton#quiet:hover { background: #e8eee6; }
QPushButton#dimensionCard { background: #ffffff; border: 1px solid #e0e6dd; border-radius: 20px; padding: 26px 30px; text-align: left; color: #28513f; font-size: 17px; font-weight: 600; }
QPushButton#dimensionCard:hover { background: #edf4eb; border: 1px solid #82a48d; }
QFrame#homeChoices { background: transparent; border: none; }
QComboBox, QDateEdit, QLineEdit { background: #ffffff; border: 1px solid #dfe5dc; border-radius: 12px; padding: 10px 38px 10px 13px; min-height: 22px; }
QComboBox:hover, QDateEdit:hover, QLineEdit:hover { border-color: #98ad9e; background: #fcfdfb; }
QComboBox:focus, QDateEdit:focus, QLineEdit:focus { border: 1px solid #4f8065; }
QComboBox::drop-down, QDateEdit::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 34px; border: none; background: #eef2eb; border-top-right-radius: 11px; border-bottom-right-radius: 11px; }
QComboBox::down-arrow, QDateEdit::down-arrow { width: 9px; height: 9px; }
"""

STYLE += r'''
/* V1.0 simplified panorama shell */
QMainWindow, QWidget { background: #f6f1e8; color: #2d332f; }
QFrame#sidebar { background: rgba(246, 243, 235, 0.98); border-right: 1px solid #ded7ca; }
QFrame#sidebar QLabel#brand { color: #2d332f; font-size: 20px; font-weight: 700; }
QListWidget#nav { color: #5f665f; }
QListWidget#nav::item:selected { background: #e3e8dc; color: #314f3d; }
QListWidget#nav::item { text-align: center; padding: 18px 6px; margin: 4px 6px; }
QLabel#pageTitle { color: #191c1a; font-size: 27px; font-weight: 700; }
QLabel#subtitle { color: #777970; }
QPushButton#topAction { background: rgba(255,255,255,0.55); border: 1px solid #ded7ca; border-radius: 18px; padding: 8px 16px; min-height: 18px; }
QPushButton#topAction:hover { background: #fffdf8; border-color: #c8bba7; color: #273d31; }
QWidget#experienceN { background: transparent; color: #27332e; }
QLabel#panoramaNet { color: #111512; font-size: 30px; font-weight: 700; }
QLabel#panoramaStatus { background: rgba(255,255,255,0.62); border: 1px solid #ded7ca; border-radius: 13px; padding: 7px 12px; color: #6b716a; }
QFrame#panoramaDetail { background: rgba(255,253,248,0.92); border: 1px solid #dfd5c7; border-radius: 20px; }
QFrame#panoramaDetail QLabel { background: transparent; }
QLabel#detailIcon { font-size: 30px; color: #8f774c; min-width: 48px; }
QLabel#detailValue { font-size: 23px; font-weight: 700; color: #315743; }
QFrame#moduleHero { background: #fffdf8; border: 1px solid #dfd5c7; border-radius: 20px; padding: 12px; }
QLabel#moduleTitle { font-size: 25px; font-weight: 700; color: #27332e; }
QLabel#moduleValue { font-size: 34px; font-weight: 700; color: #315743; }
QLabel#moduleCopy { background: rgba(255,253,248,0.8); border: 1px solid #dfd5c7; border-radius: 16px; padding: 18px; color: #58635d; }
QDockWidget#aiDock { background: #f7f2e8; border-left: 1px solid #d8d0c3; }
QWidget#aiDrawer { background: #f8f3e9; color: #2c332f; }
QLabel#aiTitle { font-size: 22px; font-weight: 700; color: #2c4037; }
QLabel#aiMeta { color: #858177; font-size: 11px; }
QLabel#contextBand { color: #5f675f; background: rgba(232,228,215,0.72); border: 0; border-radius: 10px; padding: 8px 10px; }
QLabel#correctionState { color: #7d6947; font-size: 11px; letter-spacing: 1px; }
QTextEdit#aiConversation { background: transparent; border: 0; color: #444942; padding: 4px; }
QLabel#drawerSection { font-weight: 700; color: #3c493f; }
QListWidget#candidateList { background: rgba(255,253,248,0.72); border: 1px solid #ded6c8; border-radius: 12px; outline: 0; }
QListWidget#candidateList::item { padding: 10px; border-bottom: 1px solid #ebe4d9; }
QListWidget#candidateList::item:selected { background: #e7eadf; color: #2f4e3d; }
QFrame#beforeFact { background: rgba(255,253,248,0.72); border-left: 3px solid #6d856e; border-radius: 8px; }
QFrame#afterProposal { background: rgba(248,242,227,0.82); border-left: 3px solid #b38a49; border-radius: 8px; }
QLabel#factLabel { color: #48634f; font-weight: 700; }
QLabel#suggestionLabel { color: #8a672f; font-weight: 700; }
QLabel#impactSummary { background: rgba(238,235,224,0.75); border: 0; border-radius: 10px; padding: 10px; color: #4d554f; }
QPushButton#confirmCorrection, QPushButton#aiSend { background: #617c65; color: white; border: 0; }
QPushButton#drawerClose { background: transparent; border: 0; font-size: 20px; padding: 2px; min-width: 24px; }
QLineEdit#aiPrompt { background: rgba(255,255,255,0.8); border-color: #d7cebf; }
QFrame#hairline { color: #ddd5c8; background: #ddd5c8; max-height: 1px; border: 0; }
QLabel#portfolioEvidence { color: #6f746d; font-size: 12px; background: transparent; padding: 4px 0; }
QLabel#detailMetricLabel { color: #888980; font-size: 11px; background: transparent; }
QLabel#detailMetricValue { color: #304d3e; font-size: 18px; font-weight: 650; background: transparent; }
QLabel#portfolioSegments { color: #40584c; background: transparent; padding: 7px 0 10px 0; font-size: 14px; }
QTreeWidget#portfolioTree { background: transparent; alternate-background-color: rgba(255,253,248,0.45); border: 0; outline: 0; }
QTreeWidget#portfolioTree::item { min-height: 31px; padding: 4px 3px; border-bottom: 1px solid rgba(221,213,200,0.55); }
QTreeWidget#portfolioTree::item:selected { background: #e6eadf; color: #263f33; }
QTreeWidget#portfolioTree QHeaderView::section { background: transparent; border: 0; border-bottom: 1px solid #d8d0c3; color: #777970; padding: 8px 5px; }
QLabel#portfolioProductDetail { background: transparent; border-left: 2px solid #9aa98e; padding: 8px 12px; color: #4b554f; }
QLabel#portfolioWarning { background: transparent; color: #8a6647; font-size: 12px; padding: 4px 0; }
'''
